from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from shikigen.contracts.messages import ChatCommand


@dataclass(frozen=True, slots=True)
class DelegationOrigin:
  tool_call_id: str
  agent_type: Literal["general", "bash"]
  parent_checkpoint: dict


@dataclass(frozen=True, slots=True)
class AgentRunContext:
  """本次执行的身份、事件写入接口和临时命令。"""

  thread_id: str
  run_id: str
  append_event: Callable[..., Awaitable[int]] | None = None
  command: ChatCommand | None = None
