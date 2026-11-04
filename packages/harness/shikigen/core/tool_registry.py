from __future__ import annotations

import builtins
import logging
from collections.abc import Iterable

from langchain_core.tools import BaseTool

from shikigen.contracts.tool_classification import ToolClassification, ToolKind

logger = logging.getLogger(__name__)


class ToolRegistry:
  def __init__(self) -> None:
    self.tools: dict[str, BaseTool] = {}
    self._tool_classifications: dict[str, ToolClassification] = {}

  def register(
    self,
    tool: BaseTool,
    *,
    tool_kind: ToolKind = "native",
    tool_tags: Iterable[str] = (),
  ) -> ToolRegistry:
    """注册一个工具。同名工具后来的被忽略（先注册的优先）。返回 self 支持链式调用。"""
    if tool.name in self.tools:
      logger.warning("Tool %r is already registered; skipping duplicate.", tool.name)
      return self
    classification = ToolClassification(kind=tool_kind, tags=list(tool_tags))
    self.tools[tool.name] = tool
    self._tool_classifications[tool.name] = classification
    return self

  def register_many(
    self,
    tools: builtins.list[BaseTool],
    *,
    tool_kind: ToolKind = "native",
    tool_tags: Iterable[str] = (),
  ) -> ToolRegistry:
    """批量注册。"""
    tags = list(tool_tags)
    for tool in tools:
      self.register(tool, tool_kind=tool_kind, tool_tags=tags)
    return self

  def get_classification(self, tool_name: str) -> ToolClassification:
    return self._tool_classifications[tool_name].model_copy(deep=True)

  def list(self) -> builtins.list[BaseTool]:
    """返回所有已注册工具的列表。"""
    return list(self.tools.values())

  def excluding(self, names: Iterable[str]) -> ToolRegistry:
    """返回排除指定名称的新集合；共享工具实例，不修改原集合。"""
    excluded = set(names)
    tool_registry = ToolRegistry()
    for tool_name, tool in self.tools.items():
      if tool_name not in excluded:
        classification = self.get_classification(tool_name)
        tool_registry.register(
          tool, tool_kind=classification.kind, tool_tags=classification.tags
        )
    return tool_registry

  @property
  def names(self) -> builtins.list[str]:
    """返回已注册工具名的排序列表。"""
    return sorted(self.tools.keys())
