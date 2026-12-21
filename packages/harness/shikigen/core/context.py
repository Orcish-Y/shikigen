from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class DelegationOrigin:
  tool_call_id: str
  agent_type: Literal["general", "bash"]
  parent_checkpoint: dict


@dataclass(frozen=True, slots=True)
class AgentRunContext:
  """本次执行的会话、运行身份和可选事件写入接口。"""

  thread_id: str
  run_id: str
  append_event: Callable[..., Awaitable[int]] | None = None
