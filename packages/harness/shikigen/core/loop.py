from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, Awaitable, Callable
from typing import TYPE_CHECKING, Any

from langchain_core.messages import HumanMessage
from langgraph.stream import CheckpointsTransformer
from langgraph.types import Command

from shikigen.contracts.messages import parse_chat_command
from shikigen.contracts.stream import MessageData, ToolCallData
from shikigen.core.context import AgentRunContext
from shikigen.core.execution import (
  ExecutionOutcome,
  ExecutionReason,
  RunExecution,
)
from shikigen.core.graph_events import GraphEventAdapter
from shikigen.core.graph_pause import GraphPauseCollector

if TYPE_CHECKING:
  from shikigen.callback_handler import TokenTracker
  from shikigen.core.run_manager import RunRecord


async def execute_agent_loop(
  agent,  # 编译好的 agent graph
  new_message: HumanMessage | Command,
  *,
  checkpoint: dict | None = None,
  execution: RunExecution,
  token_tracker: TokenTracker | None = None,
  append_event: Callable[..., Awaitable[int]] | None = None,
  ingest_delta: Callable[[MessageData], Awaitable[None]] | None = None,
  ingest_message: Callable[[dict[str, Any]], Awaitable[int]] | None = None,
) -> ExecutionOutcome:
  """使用新消息启动，或携带 Command 与准确 checkpoint 恢复 agent。

  顺序消费原始 messages 与根图 values，完整消息经注入接口接入。
  返回执行结果，不发布产品终态、不关闭 Stream；外部 Task 取消继续传播。
  使用 checkpoint 的 Graph 在调用退出后检查暂停；审批策略由应用负责。
  """

  if execution.abort_event.is_set():
    return ExecutionOutcome(ExecutionReason.ABORTED)

  pauses = GraphPauseCollector(execution.thread_id)

  async def consume_event_stream(event_stream: AsyncIterable[object]) -> None:
    adapter = GraphEventAdapter()
    tool_calls: dict[str, dict[str, Any]] = {}
    async for event in event_stream:
      pauses.observe(event)
      delta = adapter.delta(event)
      if delta is not None:
        if ingest_delta is not None and not delta["done"]:
          await ingest_delta(delta)
        else:
          execution.stream.publish("message", delta)
      for content in adapter.messages(event):
        if ingest_message is not None:
          await ingest_message(content)
        if content["type"] == "ai":
          for call in content["tool_calls"]:
            tool_calls[call["id"]] = call
        elif content["type"] == "tool" and ingest_message is None:
          call = tool_calls.get(content["tool_call_id"])
          if call is not None:
            data: ToolCallData = {
              "message_id": content["message_id"],
              "tool_call_id": content["tool_call_id"],
              "name": call["name"],
              "input": call["args"],
              "output": content,
            }
            execution.stream.publish("tool_call", data)

  async def wait_for_stream_outcome(
    event_stream: AsyncIterable[object],
  ) -> ExecutionReason:
    """等待流消费完成或取消信号，并在返回前回收两个等待任务。"""
    consume_task = asyncio.create_task(consume_event_stream(event_stream))
    abort_task = asyncio.create_task(execution.abort_event.wait())

    try:
      done, _ = await asyncio.wait(
        {consume_task, abort_task},
        return_when=asyncio.FIRST_COMPLETED,
      )

      if consume_task in done:
        await consume_task
        return ExecutionReason.COMPLETED
      return ExecutionReason.ABORTED
    finally:
      for task in (consume_task, abort_task):
        if not task.done():
          task.cancel()
      await asyncio.gather(consume_task, abort_task, return_exceptions=True)

  config: dict = {"configurable": {"thread_id": execution.thread_id}}
  command = None
  if isinstance(new_message, Command):
    graph_input = new_message
    config = pauses.coordinate(checkpoint)
    if config["configurable"]["checkpoint_ns"]:
      raise ValueError("Resume requires a root checkpoint")
  else:
    if checkpoint is not None:
      raise ValueError("Only resume accepts an exact checkpoint")
    command = parse_chat_command(new_message.content)
    # 命令原文已保存在业务历史中，空列表保留图中原有的对话消息。
    graph_input = {"messages": [] if command else [new_message]}

  config.setdefault("metadata", {})["run_id"] = execution.run_id

  # 将 token_tracker 挂到 LangChain callback 链上
  if token_tracker is not None:
    config.setdefault("callbacks", []).append(token_tracker)

  try:
    async with await agent.astream_events(
      graph_input,
      config=config,
      context=AgentRunContext(
        thread_id=execution.thread_id,
        run_id=execution.run_id,
        append_event=append_event,
        command=command,
      ),
      version="v3",
      transformers=[CheckpointsTransformer],
    ) as event_stream:
      # todo. 这里发布了什么？？，为什么之后 metadata，没有状态？
      execution.stream.publish("metadata", {"run_id": execution.run_id})
      outcome = await wait_for_stream_outcome(event_stream)

    if outcome is ExecutionReason.COMPLETED and getattr(agent, "checkpointer", None):
      pause = await pauses.read_pause(agent)
      if pause is not None:
        return ExecutionOutcome(ExecutionReason.INTERRUPTED, pause=pause)

  except Exception as error:
    return ExecutionOutcome(ExecutionReason.FAILED, error=error)
  else:
    return ExecutionOutcome(outcome)


async def run_agent_loop(
  agent,
  new_message: HumanMessage,
  *,
  record: RunRecord,
  token_tracker: TokenTracker | None = None,
) -> None:
  """旧应用兼容入口；第 4 步切换后删除，禁止新产品编排使用。

  保留旧调用方的内存状态和终态事件语义；它不代表状态拆分已经完成。
  """
  from shikigen.core.run_manager import RunStatus

  record.start()
  try:
    outcome = await execute_agent_loop(
      agent,
      new_message,
      execution=RunExecution(
        run_id=record.run_id,
        thread_id=record.thread_id,
        stream=record.stream,
        abort_event=record.abort_event,
      ),
      token_tracker=token_tracker,
    )
  except asyncio.CancelledError:
    record.finish(RunStatus.CANCELLED)
    raise
  if outcome.reason is ExecutionReason.FAILED:
    assert outcome.error is not None
    record.finish(RunStatus.ERROR, error=outcome.error)
    raise outcome.error
  if token_tracker is not None:
    record.stream.publish("usage", token_tracker.summary())
  record.finish(
    RunStatus.COMPLETED
    if outcome.reason is ExecutionReason.COMPLETED
    else RunStatus.CANCELLED
  )
