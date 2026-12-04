from dataclasses import dataclass

from shikigen.contracts.events import DelegationCall


@dataclass(frozen=True, slots=True)
class DelegationOrigin:
  path: tuple[DelegationCall, ...]
  parent_checkpoint: dict


@dataclass(frozen=True, slots=True)
class AgentRunContext:
  """本次根执行的身份和当前委派路径。"""

  thread_id: str
  run_id: str
  delegation_path: tuple[DelegationCall, ...] = ()
