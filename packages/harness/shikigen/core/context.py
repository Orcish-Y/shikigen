from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from shikigen.contracts.events import DelegationCall


@dataclass(frozen=True, slots=True)
class DelegationOrigin:
  path: tuple[DelegationCall, ...]
  parent_checkpoint: dict


@dataclass(frozen=True, slots=True)
class AgentRunContext:
  """本次执行的身份、委派路径和运行事件写入接口。"""

  thread_id: str
  run_id: str
  delegation_path: tuple[DelegationCall, ...] = ()
  append_event: Callable[..., Awaitable[int]] | None = None
