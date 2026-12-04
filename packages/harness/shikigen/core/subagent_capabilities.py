"""一次装配的固定子类型工具能力；不可用状态由具体执行入口处理。"""

from dataclasses import dataclass
from typing import Any

from shikigen.contracts.agents import AgentConfigurationUnavailable, AgentUnavailable
from shikigen.core.tool_registry import ToolRegistry


@dataclass(frozen=True, slots=True)
class SubagentTools:
  tool_registry: ToolRegistry
  tool_bindings: dict[str, dict[str, Any]]
  availability_error: AgentUnavailable | AgentConfigurationUnavailable | None = None
