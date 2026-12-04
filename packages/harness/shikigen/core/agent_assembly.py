"""按已保存的引用装配主、子工具及其审批绑定。"""

from dataclasses import dataclass, field
from typing import Any

from langchain_core.utils.function_calling import convert_to_openai_tool

from shikigen.app_config import SubagentsConfig
from shikigen.contracts.agents import AgentConfigurationUnavailable, AgentUnavailable
from shikigen.contracts.tool_catalog import ToolReference
from shikigen.core.subagent_capabilities import SubagentTools
from shikigen.core.tool_registry import ToolRegistry
from shikigen.tools.tool_library import ToolLibrary, ToolLibraryError


@dataclass(frozen=True, slots=True)
class RunAgentAssembly:
  """同次装配的执行图、主工具绑定和子类型工具能力。"""

  agent: Any
  tool_bindings: dict[str, dict[str, Any]]
  subagent_tools: dict[str, SubagentTools] = field(default_factory=dict)

  def require_available_subagents(self) -> None:
    """新运行要求所有已装配的子类型工具可用。"""
    for capability in self.subagent_tools.values():
      if capability.availability_error is not None:
        raise capability.availability_error


async def _assemble_tools(
  references: list[ToolReference],
  runtime_tool_registry: ToolRegistry,
  tool_library: ToolLibrary | None,
) -> tuple[ToolRegistry, dict[str, dict[str, Any]]]:
  tool_registry = ToolRegistry()
  tool_bindings = {}
  for reference in references:
    if reference.catalog == "tool_library":
      if tool_library is None:
        raise AgentUnavailable("工具库不可用")
      try:
        (tool,) = await tool_library.build_tools([reference.id])
      except ToolLibraryError as error:
        if error.status == 503:
          raise AgentConfigurationUnavailable("工具配置暂不可读，请稍后重试") from error
        raise AgentUnavailable(f"所选工具不可用：{error}") from None
      classification = tool.classification
    else:
      tool = runtime_tool_registry.tools.get(reference.id)
      if tool is None:
        raise AgentUnavailable(f"所选工具不存在：{reference.name}")
      classification = runtime_tool_registry.get_classification(reference.id)
      if classification.kind != "native":
        raise AgentUnavailable("MCP 工具请先加入工具库再选择")

    if tool.name in tool_registry.tools:
      raise AgentUnavailable(f"工具调用名称冲突：{tool.name}")
    tool_registry.register(
      tool, tool_kind=classification.kind, tool_tags=classification.tags
    )
    tool_bindings[tool.name] = {
      "tool_reference": {"catalog": reference.catalog, "id": reference.id},
      "input_schema": convert_to_openai_tool(tool)["function"]["parameters"],
    }
  return tool_registry, tool_bindings


async def assemble_selected_tools(
  references: list[ToolReference],
  *,
  runtime_tool_registry: ToolRegistry,
  tool_library: ToolLibrary | None,
  subagent_configurations: SubagentsConfig | None,
) -> tuple[ToolRegistry, dict[str, dict[str, Any]], dict[str, SubagentTools]]:
  """解析主工具与启用的子工具规则，保留子类型各自的不可用原因。"""
  tool_registry, tool_bindings = await _assemble_tools(
    references, runtime_tool_registry, tool_library
  )
  subagent_tools = {}
  if subagent_configurations is not None:
    for agent_type in ("general", "bash"):
      configuration = getattr(subagent_configurations, agent_type)
      if configuration.tools is None:
        child_tool_registry, child_tool_bindings = tool_registry, tool_bindings
      else:
        child_references = [
          reference
          for reference in configuration.tools
          if not (reference.catalog == "runtime" and reference.id == "task")
        ]
        try:
          child_tool_registry, child_tool_bindings = await _assemble_tools(
            child_references, runtime_tool_registry, tool_library
          )
        except (AgentUnavailable, AgentConfigurationUnavailable) as error:
          subagent_tools[agent_type] = SubagentTools(ToolRegistry(), {}, error)
          continue
      child_tool_registry = child_tool_registry.excluding(
        {*configuration.disallowed_tools, "task"}
      )
      subagent_tools[agent_type] = SubagentTools(
        child_tool_registry,
        {name: child_tool_bindings[name] for name in child_tool_registry.tools},
      )
  return tool_registry, tool_bindings, subagent_tools
