"""SSE wire models and projection, independent of FastAPI and storage writes."""

import json
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter
from shikigen.contracts.events import (
  EVENT,
  ApprovalInvalidated,
  ApprovalRequired,
  ApprovalResolved,
  CompactionPayload,
  DurableEvent,
  Lifecycle,
  Usage,
)
from shikigen.contracts.messages import CompleteMessage, Identity, StrictModel
from shikigen.contracts.stream import StreamEventVariant


class MetadataData(StrictModel):
  thread_id: Identity
  run_id: Identity
  status: Literal["running", "completed", "cancelled", "interrupted", "error"]
  usage: Usage | None = None
  usage_pending: bool | None = None


class DeltaData(StrictModel):
  seq: Annotated[int, Field(gt=0)]
  message_id: Identity
  field: Literal["content", "reasoning"]
  value: str


class MessageEvent(StrictModel):
  seq: Annotated[int, Field(gt=0)]
  created_at: str
  category: Literal["message"]
  event_type: Literal["created"]
  payload: CompleteMessage


class LifecycleEvent(StrictModel):
  seq: Annotated[int, Field(gt=0)]
  created_at: str
  category: Literal["lifecycle"]
  event_type: Literal["status_changed"]
  payload: Lifecycle


class ApprovalEvent(StrictModel):
  seq: Annotated[int, Field(gt=0)]
  created_at: str
  category: Literal["approval"]
  event_type: Literal["required", "resolved", "invalidated"]
  payload: Annotated[
    ApprovalRequired | ApprovalResolved | ApprovalInvalidated,
    Field(discriminator="status"),
  ]


class CompactionEvent(StrictModel):
  seq: Annotated[int, Field(gt=0)]
  created_at: str
  category: Literal["compaction"]
  event_type: Literal["started", "completed", "failed", "unchanged"]
  payload: CompactionPayload


class StreamErrorData(StrictModel):
  code: Identity
  message: Identity
  recoverable: bool


class MetadataEnvelope(StrictModel):
  event: Literal["metadata"] = "metadata"
  data: MetadataData


class DeltaEnvelope(StrictModel):
  event: Literal["delta"] = "delta"
  data: DeltaData


class EventEnvelope(StrictModel):
  event: Literal["event"] = "event"
  data: Annotated[
    MessageEvent | LifecycleEvent | ApprovalEvent | CompactionEvent,
    Field(discriminator="category"),
  ]


class ErrorEnvelope(StrictModel):
  event: Literal["error"] = "error"
  data: StreamErrorData


type SseEnvelope = MetadataEnvelope | DeltaEnvelope | EventEnvelope | ErrorEnvelope
type SseEvent = SseEnvelope

SSE_EVENT = TypeAdapter(Annotated[SseEnvelope, Field(discriminator="event")])


def encode_sse(envelope: SseEnvelope) -> str:
  validated = SSE_EVENT.validate_python(envelope)
  data = json.dumps(
    validated.data.model_dump(mode="json", exclude_unset=True),
    ensure_ascii=False,
    allow_nan=False,
    separators=(",", ":"),
  )
  # No SSE id: the in-memory Stream id is not a durable replay cursor.
  return f"event: {validated.event}\ndata: {data}\n\n"


def observation_error(code: str) -> str:
  return encode_sse(
    ErrorEnvelope(
      data=StreamErrorData(
        code=code,
        message="Observation failed; read persisted run facts.",
        recoverable=True,
      )
    )
  )


def project_run_event(
  event: DurableEvent,
) -> MessageEvent | LifecycleEvent | ApprovalEvent | CompactionEvent:
  """JSON 查询与 SSE 共用的公开已提交事件，保留载荷中的原字段。"""
  return EventEnvelope.model_validate(
    {
      "data": {
        "seq": event.seq,
        "created_at": event.created_at,
        "category": event.category,
        "event_type": {
          "message": "created",
          "compaction": event.event_type.removeprefix("compaction_"),
          "approval": event.event_type.removeprefix("approval_"),
          "lifecycle": "status_changed",
        }[event.category],
        "payload": event.content.model_dump(mode="json", exclude_unset=True),
      }
    }
  ).data


class RunSseEncoder:
  """Project an execution stream into four SSE envelope kinds."""

  def __init__(self, thread_id: str, run_id: str):
    self.thread_id = thread_id
    self.run_id = run_id
    self.status: Literal[
      "running", "completed", "cancelled", "interrupted", "error"
    ] = "running"

  def encode(self, event: StreamEventVariant) -> str | None:
    parsed = EVENT.validate_python({"event": event.event, "data": event.data})
    if parsed.event == "durable_event":
      return encode_sse(EventEnvelope(data=project_run_event(parsed.data)))
    if parsed.event == "message":
      if parsed.data.done:
        return None
      return encode_sse(
        DeltaEnvelope.model_validate(
          {
            "data": {
              "message_id": parsed.data.message_id,
              "seq": parsed.data.seq,
              "field": "content",
              "value": parsed.data.text,
            }
          }
        )
      )
    if parsed.event == "tool_call":
      # Complete tool results arrive as committed message events.
      return None
    if parsed.event == "stream_failed":
      return observation_error(parsed.data.code)
    if parsed.event == "status":
      self.status = parsed.data.status
    elif parsed.event == "error":
      self.status = "error"
    data = MetadataData(
      thread_id=self.thread_id,
      run_id=self.run_id,
      status=self.status,
    )
    if parsed.event == "usage":
      data.usage = parsed.data
    return encode_sse(MetadataEnvelope(data=data))
