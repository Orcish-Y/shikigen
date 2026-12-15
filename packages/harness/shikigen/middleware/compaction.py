"""记录单次摘要调用的截断状态和运行事件。"""

from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.outputs import ChatGeneration, LLMResult

from shikigen.contracts.events import (
  CompactionCompleted,
  CompactionFailed,
  CompactionPayload,
  CompactionStarted,
  CompactionUnchanged,
)


class CompactionRecorder(BaseCallbackHandler):
  def __init__(
    self, append_event: Callable[..., Awaitable[int]] | None, tokens_before: int
  ):
    self._append_event = append_event
    self._attempt = CompactionStarted(
      compaction_id=uuid4().hex, tokens_before=tokens_before
    )
    self._summary_call_id: UUID | None = None
    self.is_truncated = False

  async def on_chat_model_start(
    self, serialized, messages, *, run_id: UUID, metadata=None, **kwargs
  ):
    if (metadata or {}).get("lc_source") == "summarization":
      self._summary_call_id = run_id

  async def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs):
    if run_id != self._summary_call_id:
      return
    self._summary_call_id = None
    self.is_truncated = any(
      (generation.generation_info or {}).get("finish_reason") == "length"
      or isinstance(generation, ChatGeneration)
      and generation.message.response_metadata.get("finish_reason") == "length"
      for group in response.generations
      for generation in group
    )

  async def _publish_event(self, payload: CompactionPayload) -> None:
    if self._append_event is None:
      return
    phase = "started" if isinstance(payload, CompactionStarted) else "result"
    await self._append_event(
      category="compaction",
      event_type=payload.event_type,
      event_key=f"compaction:{payload.compaction_id}:{phase}",
      content=payload.model_dump(),
    )

  async def start_attempt(self) -> None:
    await self._publish_event(self._attempt)

  async def complete_summary(self, tokens_after: int) -> str:
    await self._publish_event(
      CompactionCompleted(**self._attempt.model_dump(), tokens_after=tokens_after)
    )
    return self._attempt.compaction_id

  async def reject_summary(self, reason: str, tokens_after: int | None = None) -> None:
    estimate = self._attempt.model_dump()
    if tokens_after is None:
      await self._publish_event(CompactionFailed(**estimate, reason=reason))
    else:
      await self._publish_event(
        CompactionUnchanged(**estimate, tokens_after=tokens_after, reason=reason)
      )
