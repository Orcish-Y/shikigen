"""主 Agent 的自动压缩只替换图消息，保留当前 Run 和近期完整轮次。"""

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


class LeadSummarizationMiddleware(SummarizationMiddleware[Any, AgentRunContext]):
  @classmethod
  def create_for_model(
    cls, model: BaseChatModel, system_prompt: str | None, tools: list[BaseTool]
  ) -> Self | None:
    """装配时解析一次输入上限，无法确定时跳过自动压缩。"""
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
    self.input_token_limit = input_token_limit
    self.compaction_threshold = (input_token_limit * 4 + 4) // 5
    super().__init__(
      model,
      trigger=("tokens", max(1, self.compaction_threshold)),
      keep=("messages", 20),
      trim_tokens_to_summarize=None,
    )
    # 装配完成后系统指令和工具定义固定，避免每轮重新生成工具 schema。
    self.fixed_tokens = count_tokens_approximately(
      [SystemMessage(content=system_prompt)] if system_prompt else [],
      tools=list(tools),
    )

  def _estimate_input_tokens(self, messages: list[AnyMessage]) -> int:
    return self.fixed_tokens + count_tokens_approximately(messages)

  def _check_capacity(self, tokens: int) -> None:
    if tokens > self.input_token_limit:
      raise ValueError(
        f"上下文超限，预计输入 {tokens} token，可用 {self.input_token_limit} token"
      )

  async def abefore_model(
    self, state: AgentState, runtime: Runtime[AgentRunContext]
  ) -> dict[str, Any] | None:
    messages = state["messages"]
    tokens_before = self._estimate_input_tokens(messages)
    if tokens_before < self.compaction_threshold:
      return None
    turn_start_indices = [
      i
      for i, message in enumerate(messages)
      if isinstance(message, HumanMessage) and not is_summary_message(message)
    ]
    if not turn_start_indices:
      return None
    self._check_capacity(
      self._estimate_input_tokens(messages[turn_start_indices[-1] :])
    )
    cutoff = self._determine_cutoff_index(messages)
    # 向前退到用户问题。切点前至少要有一轮新对话，不能只重写已有摘要。
    boundary = next((i for i in reversed(turn_start_indices) if i <= cutoff), 0)
    if boundary <= turn_start_indices[0]:
      return None
    if not any(
      isinstance(m, AIMessage) and not m.tool_calls
      for m in messages[turn_start_indices[0] : boundary]
    ):
      return None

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
        summary = await summary_middleware._acreate_summary(messages[:boundary])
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
    retained_messages = messages[boundary:]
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
