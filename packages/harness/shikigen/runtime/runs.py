"""产品 Run 的创建、执行协调、等待与查询。"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable, Collection, Coroutine
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any
from weakref import WeakValueDictionary

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from shikigen.checkpoint.reader import read_checkpoint
from shikigen.contracts.agents import AgentRunConfiguration, AgentUnavailable
from shikigen.contracts.events import (
  ApprovalSubmission,
  InterruptResponse,
)
from shikigen.contracts.runs import (
  ActiveRun,
  ApprovalConflict,
  CommittedEvent,
  ExecutionStopped,
  ObservationUnavailable,
  RunNotFound,
  RunSnapshot,
  RunStatus,
  StorageConflict,
)
from shikigen.core.approval import validate_responses
from shikigen.core.execution import (
  ExecutionRegistry,
  RunExecution,
)
from shikigen.persistence import ChatStore
from shikigen.persistence.database import committed_query
from shikigen.runtime.agents import AgentService
from shikigen.runtime.lifecycle import ApplicationLifecycle
from shikigen.runtime.recovery import RunRecoveryCoordinator
from shikigen.runtime.run_consistency import (
  RunCheckpointMismatch,
  RunEventMismatch,
  validate_run_checkpoint_consistency,
  validate_run_event_consistency,
)
from shikigen.runtime.run_execution import RunExecutionCoordinator
from shikigen.runtime.run_observation import RunObservation
from shikigen.runtime.run_transitions import RunTransitions
from shikigen.utils.text_safety import replace_surrogates


class RunService:
  def __init__(
    self,
    *,
    store: ChatStore,
    executions: ExecutionRegistry,
    lifecycle: ApplicationLifecycle,
    transitions: RunTransitions,
    coordinator: RunExecutionCoordinator,
    agent_service: AgentService,
    checkpointer: BaseCheckpointSaver | None = None,
  ) -> None:
    self._thread_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
    self._store = store
    self._executions = executions
    self._lifecycle = lifecycle
    self._transitions = transitions
    self._coordinator = coordinator
    self._agent_service = agent_service
    self._checkpointer = checkpointer
    self.recovery = RunRecoveryCoordinator(
      agent_service=agent_service,
      store=store,
      executions=executions,
      transitions=self._transitions,
      checkpointer=checkpointer,
    )

  async def _accept[T](
    self, thread_id: str, operation: Callable[[], Coroutine[Any, Any, T]]
  ) -> T:
    async def coordinated() -> T:
      async with self.coordinate_threads((thread_id,)):
        return await operation()

    return await self._lifecycle.accept(coordinated())

  @asynccontextmanager
  async def coordinate_threads(
    self, thread_ids: Collection[str]
  ) -> AsyncIterator[None]:
    """统一按会话 ID 取锁，再进入智能体接收协调。"""
    async with AsyncExitStack() as stack:
      for thread_id in sorted(set(thread_ids)):
        lock = self._thread_locks.setdefault(thread_id, asyncio.Lock())
        await stack.enter_async_context(lock)
      yield

  async def list_active_runs_for_agent(self, agent_id: str) -> list[ActiveRun]:
    """读取归属该智能体的全部未终结运行，包括无本地句柄的待审批运行。"""
    with committed_query():
      return await self._store.list_active_runs_for_agent(agent_id)

  async def start_run(
    self,
    thread_id: str,
    message: str,
    *,
    run_configuration: AgentRunConfiguration | None = None,
  ) -> RunExecution:
    async def start() -> RunExecution:
      agent_id = await self._store.get_thread_agent_id(thread_id)
      # 终态的旧执行必须退出后，才可复用同一会话的 checkpoint。
      for previous in self._executions.for_thread(thread_id):
        run = await self._read_run(thread_id, previous.run_id)
        if RunStatus(run["status"]).terminal:
          await self._coordinator.drain(previous)
      if self._checkpointer is not None:
        snapshot = await read_checkpoint(self._checkpointer, thread_id)
        previous_run_id = snapshot.metadata.get("run_id") if snapshot else None
        if previous_run_id is not None:
          previous_run = await self._store.get_run(previous_run_id, thread_id)
          if previous_run is not None and RunStatus(previous_run["status"]).terminal:
            # 只核对、不补写，差异未处理前不能带着旧任务开始新执行。
            try:
              await validate_run_event_consistency(
                self._store,
                thread_id=thread_id,
                run_id=previous_run_id,
              )
              await validate_run_checkpoint_consistency(
                self._store,
                self._checkpointer,
                thread_id=thread_id,
                run_id=previous_run_id,
              )
            except (RunEventMismatch, RunCheckpointMismatch) as error:
              raise StorageConflict(str(error)) from error
      run_id = uuid.uuid4().hex
      entry = HumanMessage(id=uuid.uuid4().hex, content=replace_surrogates(message))
      async with self._agent_service.coordinate_execution():
        selected_run_configuration = run_configuration
        if selected_run_configuration is None and agent_id is not None:
          agent_configuration = await self._agent_service.resolve_agent(
            agent_id, purpose="new_execution"
          )
          selected_run_configuration = AgentRunConfiguration.from_configuration(
            agent_configuration
          )
        created = await self._transitions.create_run(
          run_id=run_id,
          thread_id=thread_id,
          entry_message=entry,
        )
      try:
        if selected_run_configuration is None:
          raise AgentUnavailable("会话尚未关联智能体，无法装配执行")
        assembly = await self._agent_service.create_run_agent(
          selected_run_configuration
        )
        assembly.require_available_subagents()
      except Exception as error:
        return await self._coordinator.settle_start_failure(
          error=error,
          thread_id=thread_id,
          run_id=run_id,
          initial_events=created.events,
        )
      return await self._coordinator.start(
        agent=assembly.agent,
        message=entry,
        thread_id=thread_id,
        run_id=run_id,
        initial_events=created.events,
      )

    return await self._accept(thread_id, start)

  async def resume_run(
    self,
    thread_id: str,
    run_id: str,
    responses: dict[str, InterruptResponse] | dict[str, Any],
    *,
    run_configuration: AgentRunConfiguration | None = None,
    expected_checkpoint_id: str | None = None,
  ) -> RunExecution:
    """接受当前全部审批响应；同 Run 在准确 checkpoint 上开启下一次执行。

    冲突后读取既有事实收敛。调用者断开不撤销已接收的响应或后台执行。
    """
    submission = ApprovalSubmission.model_validate({"responses": responses})

    async def resume() -> RunExecution:
      run = await self._read_run(thread_id, run_id)
      if run["status"] != "interrupted":
        raise ApprovalConflict("Run is not waiting for approval; read current facts")
      previous = self._executions.get(thread_id, run_id)
      if previous is not None:
        await self.wait_run(previous)
      async with self._agent_service.coordinate_execution():
        agent, required = await self.recovery.prepare_resume(
          run,
          run_configuration=run_configuration,
          expected_checkpoint_id=expected_checkpoint_id,
        )
        validate_responses(required, submission)
        accepted = await self._transitions.accept_approval_decisions(
          thread_id=thread_id, run_id=run_id, submission=submission
        )
      return await self._coordinator.start(
        agent=agent,
        message=Command(resume=accepted.resume),
        checkpoint=accepted.checkpoint,
        thread_id=thread_id,
        run_id=run_id,
        initial_events=accepted.events,
      )

    return await self._accept(thread_id, resume)

  async def cancel_run(self, thread_id: str, run_id: str) -> RunSnapshot:
    """停止本地执行，两边独立收尾后校验；已有终态不重复写入。"""

    return await self._accept(
      thread_id, lambda: self.cancel_run_in_locked_thread(thread_id, run_id)
    )

  async def cancel_run_in_locked_thread(
    self, thread_id: str, run_id: str
  ) -> RunSnapshot:
    """在调用方已持有会话锁时复用取消与持久化收尾。"""
    return await self._coordinator.cancel(thread_id, run_id)

  async def wait_run(self, execution: RunExecution) -> RunSnapshot:
    """等待这次执行及持久化收尾，返回已提交状态（包括 interrupted）。

    句柄在注册表移除后仍可等待。停止等待不取消执行；Task 异常原样传播。
    跨进程或只保存了 ID 的调用方使用 read_run，不从 EOF 推断完成。
    """
    await self._coordinator.wait(execution)
    row = await self._read_run(execution.thread_id, execution.run_id)
    status = RunStatus(row["status"])
    if not status.terminal and status is not RunStatus.INTERRUPTED:
      raise ExecutionStopped("Execution ended without a committed result")
    return row

  async def read_run(self, thread_id: str, run_id: str) -> RunSnapshot:
    async def read() -> RunSnapshot:
      run = await self._read_run(thread_id, run_id)
      if run["status"] == "interrupted":
        return await self.recovery.reconcile_run(thread_id, run_id)
      return run

    async with self.coordinate_threads((thread_id,)):
      return await read()

  async def get_run_snapshot(self, thread_id: str, run_id: str) -> RunSnapshot:
    """只读已提交快照；不校验 checkpoint、不恢复执行、不写恢复错误。"""
    with committed_query():
      run = await self._read_run(thread_id, run_id)
      RunStatus(run["status"])
      return run

  async def _read_run(self, thread_id: str, run_id: str) -> RunSnapshot:
    row = await self._store.get_run(run_id, thread_id)
    if row is None:
      raise RunNotFound("Run not found")
    return row

  async def list_run_messages(
    self, thread_id: str, run_id: str
  ) -> list[CommittedEvent]:
    messages = await self._store.list_messages_by_run(thread_id, run_id)
    if messages is None:
      raise RunNotFound("Run not found")
    return messages

  async def list_run_events(self, thread_id: str, run_id: str) -> list[CommittedEvent]:
    """纯读有序已提交事件；不执行 checkpoint 恢复或写入运行状态。"""
    with committed_query():
      return await self._store.list_run_events(thread_id, run_id)

  async def observe_run(self, thread_id: str, run_id: str) -> RunObservation:
    """全量重建并跟随已有执行；返回后调用者负责 aclose。

    数据库只交付 invocation 起点之前的事实，不能把查询时 MAX(seq)
    当作提交水位；本次 invocation 由完整缓存和实时订阅交付。

    Raises:
      RunNotFound: 指定 Thread 或 Run 不存在。
      ObservationUnavailable: Run 仍在运行但本地无活跃执行对象，可稍后重试。
    """
    run = await self.read_run(thread_id, run_id)
    execution = None
    if run["status"] == "running":
      execution = self._executions.get(thread_id, run_id)
      if execution is None:
        # 首次读取之后执行可能已经完成并从注册表移除。
        run = await self.read_run(thread_id, run_id)
        if run["status"] == "running":
          raise ObservationUnavailable("Local execution unavailable; retry observation")
    return await RunObservation.rebuild(run, store=self._store, execution=execution)
