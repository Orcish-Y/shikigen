"""自动压缩当前图的消息，保留用户请求或委派任务原文和近期完整工具组。"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from copy import copy
from typing import Any, Self

from langchain.agents.middleware import (
  AgentState,
  ModelRequest,
  ModelResponse,
  SummarizationMiddleware,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
  AIMessage,
  AnyMessage,
  HumanMessage,
  RemoveMessage,
  SystemMessage,
  ToolMessage,
)
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.tools import BaseTool
from langgraph.graph.message import REMOVE_ALL_MESSAGES
from langgraph.runtime import Runtime

from shikigen.contracts.messages import is_summary_message
from shikigen.core.context import AgentRunContext
from shikigen.core.model import resolve_model_input_token_limit
from shikigen.middleware.compaction import CompactionRecorder

SUMMARY_TIMEOUT_SECONDS = 120


class ContextCompactionMiddleware(SummarizationMiddleware[Any, AgentRunContext]):
  @classmethod
  def create_for_model(
    cls,
    model: BaseChatModel,
    system_prompt: str | None,
    tools: list[BaseTool],
    *,
    enabled: bool,
  ) -> Self | None:
    """装配时解析一次输入上限，无法确定时跳过自动压缩。"""
    if not enabled:
      return None
    input_token_limit = resolve_model_input_token_limit(model)
    if input_token_limit is None:
      return None
    return cls(model, input_token_limit, system_prompt, tools)

  def __init__(
    self,
    model: BaseChatModel,
    input_token_limit: int,
    system_prompt: str | None,
    tools: list[BaseTool],
  ):
    self._is_deepseek = model._llm_type == "chat-deepseek"
    self._should_count_reasoning = self._is_deepseek and bool(tools)
    self.input_token_limit = input_token_limit
    self.compaction_threshold = (input_token_limit * 4 + 4) // 5
    super().__init__(
      model,
      trigger=("tokens", max(1, self.compaction_threshold)),
      keep=("messages", 20),
      trim_tokens_to_summarize=None,
    )
    # 装配完成后系统指令和工具定义固定，避免每轮重新生成工具 schema。
    self.fixed_tokens = count_tokens_approximately([], tools=list(tools))
    if system_prompt:
      self.fixed_tokens += self._estimate_message_tokens(
        [SystemMessage(content=system_prompt)]
      )

  def _estimate_message_tokens(self, messages: list[AnyMessage]) -> int:
    tokens = count_tokens_approximately(messages)
    if not self._is_deepseek:
      return tokens
    # 中文长结果按四字符估算会明显偏低。正文补计 UTF-8 多字节差额，
    # 工具请求回传的推理文本不在官方估算内，按完整字节数计入。
    extra_bytes = 0
    for message in messages:
      text = message.text
      extra_bytes += len(text.encode("utf-8")) - len(text)
      if self._should_count_reasoning and isinstance(message, AIMessage):
        reasoning = message.additional_kwargs.get("reasoning_content")
        if isinstance(reasoning, str):
          extra_bytes += len(reasoning.encode("utf-8"))
    return tokens + (extra_bytes + 3) // 4

  def _estimate_input_tokens(self, messages: list[AnyMessage]) -> int:
    return self.fixed_tokens + self._estimate_message_tokens(messages)

  def _check_capacity(self, tokens: int) -> None:
    if tokens > self.input_token_limit:
      raise ValueError(
        f"上下文超限，预计输入 {tokens} token，可用 {self.input_token_limit} token"
      )

  def _partition_compaction_messages(
    self, messages: list[AnyMessage]
  ) -> tuple[list[AnyMessage], list[AnyMessage]] | None:
    candidate_cutoff = self._determine_cutoff_index(messages)
    if not candidate_cutoff:
      return None
    turn_start_indices = [
      i
      for i, message in enumerate(messages)
      if isinstance(message, HumanMessage) and not is_summary_message(message)
    ]
    if not turn_start_indices:
      return None

    current_turn_start = turn_start_indices[-1]
    current_turn_cutoff = self._find_current_turn_cutoff(
      messages, current_turn_start, candidate_cutoff
    )
    if current_turn_cutoff is not None:
      # 摘要模型也需要任务背景。对话请求中只保留一份用户原文。
      retained_messages = [
        messages[current_turn_start],
        *messages[current_turn_cutoff:],
      ]
      return messages[:current_turn_cutoff], retained_messages

    history_cutoff = self._find_history_cutoff(
      messages, turn_start_indices, candidate_cutoff
    )
    if history_cutoff is None:
      return None
    return messages[:history_cutoff], messages[history_cutoff:]

  @staticmethod
  def _find_current_turn_cutoff(
    messages: list[AnyMessage], current_turn_start: int, candidate_cutoff: int
  ) -> int | None:
    """从本轮用户请求之后连续扫描完整工具组，遇到未完成的调用就停止。"""
    first_tool_index = current_turn_start + 1
    cutoff = first_tool_index
    while cutoff < candidate_cutoff:
      tool_request = messages[cutoff]
      if not isinstance(tool_request, AIMessage) or not tool_request.tool_calls:
        break
      tool_group_end = cutoff + 1 + len(tool_request.tool_calls)
      if tool_group_end > candidate_cutoff:
        break
      tool_results = messages[cutoff + 1 : tool_group_end]
      if {m.tool_call_id for m in tool_results if isinstance(m, ToolMessage)} != {
        call["id"] for call in tool_request.tool_calls
      }:
        break
      cutoff = tool_group_end
    return cutoff if cutoff > first_tool_index else None

  @staticmethod
  def _find_history_cutoff(
    messages: list[AnyMessage], turn_start_indices: list[int], candidate_cutoff: int
  ) -> int | None:
    """退到最近的用户轮次起点，确保待压缩的历史中至少有一次普通 AI 回复。"""
    history_cutoff = next(
      (i for i in reversed(turn_start_indices) if i <= candidate_cutoff), 0
    )
    history = messages[turn_start_indices[0] : history_cutoff]
    if not any(isinstance(m, AIMessage) and not m.tool_calls for m in history):
      return None
    return history_cutoff

  async def abefore_model(
    self, state: AgentState, runtime: Runtime[AgentRunContext]
  ) -> dict[str, Any] | None:
    messages = state["messages"]
    tokens_before = self._estimate_input_tokens(messages)
    if tokens_before < self.compaction_threshold:
      return None
    partition = self._partition_compaction_messages(messages)
    if partition is None:
      return None
    messages_to_summarize, retained_messages = partition
    append_event = runtime.context.append_event if runtime.context is not None else None
    recorder = CompactionRecorder(append_event, tokens_before)
    await recorder.start_attempt()
    try:
      async with asyncio.timeout(SUMMARY_TIMEOUT_SECONDS):
        # 回调只跟踪本次官方摘要调用，直接执行图时也能识别截断。
        summary_middleware = copy(self)
        summary_middleware._summary_model = self._summary_model.with_config(
          callbacks=[recorder]
        )
        summary = await summary_middleware._acreate_summary(messages_to_summarize)
    except asyncio.CancelledError:
      try:
        await recorder.reject_summary("压缩已取消")
      except Exception:
        logging.getLogger(__name__).exception("未能记录摘要取消事件")
      raise
    except TimeoutError:
      await recorder.reject_summary("摘要生成超时")
      return None
    except Exception:
      await recorder.reject_summary("摘要模型调用失败")
      return None
    if recorder.is_truncated or not summary.strip():
      await recorder.reject_summary(
        "摘要被截断" if recorder.is_truncated else "摘要为空"
      )
      return None

    (candidate,) = self._build_new_messages(summary)
    tokens_after = self._estimate_input_tokens([candidate, *retained_messages])
    if tokens_after >= tokens_before:
      await recorder.reject_summary("压缩后输入没有变小", tokens_after)
      return None
    candidate.id = await recorder.complete_summary(tokens_after)
    return {
      "messages": [RemoveMessage(id=REMOVE_ALL_MESSAGES), candidate, *retained_messages]
    }

  async def awrap_model_call(
    self,
    request: ModelRequest[AgentRunContext],
    handler: Callable[[ModelRequest[AgentRunContext]], Awaitable[ModelResponse]],
  ) -> ModelResponse:
    self._check_capacity(self._estimate_input_tokens(request.messages))
    return await handler(request)
