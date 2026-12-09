"""产品 Run 的状态与应用错误；不依赖执行资源或传输协议。"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, TypedDict

from shikigen.contracts.stream import UsageData


class RunStatus(StrEnum):
  RUNNING = "running"
  INTERRUPTED = "interrupted"
  COMPLETED = "completed"
  ERROR = "error"
  CANCELLED = "cancelled"

  @property
  def terminal(self) -> bool:
    return self in (self.COMPLETED, self.ERROR, self.CANCELLED)


class RunError(RuntimeError):
  """可由非 HTTP 调用方直接处理的应用错误。"""


class ThreadNotFound(RunError):
  pass


class RunNotFound(RunError):
  pass


class QueryUnavailable(RunError):
  """持久数据暂不可读；不改变运行事实，调用方稍后重试。"""


class StorageConflict(RunError):
  """持久身份或排他约束冲突，可由 HTTP 映射为 409。"""


class ThreadBusy(StorageConflict):
  pass


class MessageConflict(StorageConflict):
  """相同事件身份对应不同的完整事实。"""


class ApprovalConflict(StorageConflict):
  """审批已被接受或响应对应旧暂停；调用者应读取当前事实。"""


class ApprovalConfigurationConflict(ApprovalConflict):
  """原动作与当前工具或执行图不兼容，审批与所属 Run 已结束。"""


class InvalidApprovalResponse(RunError):
  """响应数量或决策不符合当前审批请求。"""


@dataclass(frozen=True, slots=True)
class AcceptedApproval:
  checkpoint: dict[str, Any]
  resume: dict[str, Any]
  events: tuple["CommittedEvent", ...]


class InvalidRunState(RunError):
  """持久状态或生命周期事实不支持本次操作。"""


@dataclass(frozen=True, slots=True)
class ActiveRun:
  run_id: str
  thread_id: str
  status: RunStatus


class RunSnapshot(TypedDict):
  id: str
  thread_id: str
  status: str
  error: str | None
  error_code: str | None
  created_at: str
  updated_at: str
  completed_at: str | None
  usage: UsageData | None
  usage_pending: bool


class CommittedEvent(TypedDict):
  id: int
  thread_id: str
  run_id: str
  seq: int
  event_type: str
  category: str
  event_key: str | None
  content: Any
  metadata: dict[str, Any]
  created_at: str


class ThreadMessage(CommittedEvent):
  """完整会话消息及查询时所属 Run 的状态，不修改已保存的正文。"""

  run_status: RunStatus


@dataclass(frozen=True, slots=True)
class EventWriteResult:
  event: CommittedEvent
  inserted: bool = field(compare=False)


@dataclass(frozen=True, slots=True)
class RunWriteResult:
  run: RunSnapshot
  events: tuple[CommittedEvent, ...]


class ExecutionStopped(RunError):
  """本地执行被停止；不代表已持久取消。"""


@dataclass(frozen=True, slots=True)
class CommittedRunState:
  """存储已提交的本次执行结果；interrupted 仍是非终态。"""

  status: RunStatus
  error: str | None = None
  error_code: str | None = None
  events: tuple[CommittedEvent, ...] = ()
  changed: bool = field(default=True, compare=False)
  usage: UsageData | None = None

  def __post_init__(self) -> None:
    status = RunStatus(self.status)
    if status is RunStatus.RUNNING:
      raise ValueError("Execution settlement must finish or interrupt the invocation")
    object.__setattr__(self, "status", status)


class ObservationUnavailable(RunError):
  """Run 仍在运行但无法定位本地执行；观察者可以重试。"""


class RecoveryUnavailable(ObservationUnavailable, InvalidRunState):
  """恢复依赖暂时不可用，原持久状态保持不变，可以重试。"""
