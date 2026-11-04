"""已保存智能体的只读管理入口；本阶段不改变日常 Graph 的所有权。"""

from shikigen.app_config import AppConfig
from shikigen.contracts.agents import (
  AgentCatalog,
  AgentConfiguration,
  AgentNotFound,
  AgentPreview,
  AgentToolPreview,
  AgentToolReference,
  AgentUnavailable,
)
from shikigen.contracts.tool_definitions import AnyToolDefinition
from shikigen.core.approval import APPROVAL_POLICY
from shikigen.core.tool_assembly import create_builtin_registry
from shikigen.core.tool_registry import ToolRegistry
from shikigen.middleware.goal_middleware import DEFAULT_MAX_CONTINUATIONS
from shikigen.persistence.agent_store import AgentStore
from shikigen.persistence.database import committed_query
from shikigen.tools.tool_library import ToolLibrary, ToolLibraryError


class AgentService:
  def __init__(
    self,
    store: AgentStore,
    config: AppConfig,
    tool_registry: ToolRegistry | None = None,
    *,
    tool_library: ToolLibrary | None = None,
  ):
    self._store = store
    self._config = config
    self._tool_library = tool_library
    self._runtime_tool_registry = (
      tool_registry if tool_registry is not None else create_builtin_registry()
    )

  def _preview_tool(
    self,
    reference: AgentToolReference,
    tool_definitions: dict[str, AnyToolDefinition],
    library_error: str | None,
  ) -> AgentToolPreview:
    if reference.catalog == "runtime":
      tool = self._runtime_tool_registry.tools.get(reference.id)
      if tool is None:
        return AgentToolPreview(
          **reference.model_dump(), unavailable_reason="运行时工具不存在"
        )
      classification = self._runtime_tool_registry.get_classification(reference.id)
      return AgentToolPreview(
        catalog=reference.catalog,
        id=reference.id,
        name=tool.name,
        kind=classification.kind,
        tags=classification.tags,
      )
    definition = tool_definitions.get(reference.id)
    if definition is None:
      return AgentToolPreview(
        **reference.model_dump(), unavailable_reason=library_error or "工具已删除"
      )
    return AgentToolPreview(
      catalog=reference.catalog,
      id=reference.id,
      name=definition.name,
      kind=definition.kind,
      tags=definition.tags,
      unavailable_reason=None if definition.enabled else "工具已停用",
    )

  async def _preview_configurations(
    self, configurations: list[AgentConfiguration]
  ) -> list[AgentPreview]:
    tool_definitions: dict[str, AnyToolDefinition] = {}
    library_error: str | None = None
    if any(
      reference.catalog == "tool_library"
      for configuration in configurations
      for reference in configuration.tools
    ):
      if self._tool_library is None:
        library_error = "工具库不可用"
      else:
        try:
          definitions, _ = await self._tool_library.list_tools()
          tool_definitions = {definition.id: definition for definition in definitions}
        except ToolLibraryError:
          library_error = "工具库暂不可读，请重试"
    return [
      AgentPreview(
        **configuration.model_dump(exclude={"tools", "model_name"}),
        tools=[
          self._preview_tool(reference, tool_definitions, library_error)
          for reference in configuration.tools
        ],
        model_name=configuration.model_name or self._config.model.default,
        model_provider=self._config.model.provider,
        approval_tools=sorted(
          tool_name for tool_name, policy in APPROVAL_POLICY.items() if policy
        ),
        goal_max_continuations=DEFAULT_MAX_CONTINUATIONS,
      )
      for configuration in configurations
    ]

  async def list_agents(self) -> AgentCatalog:
    with committed_query():
      agents, default_agent_id = await self._store.list_agents()
      return AgentCatalog(
        data=await self._preview_configurations(
          [agent for agent in agents if not agent.is_deleted]
        ),
        default_agent_id=default_agent_id,
      )

  async def get_agent(self, agent_id: str) -> AgentPreview:
    with committed_query():
      configuration = await self._store.get_agent(agent_id)
      if configuration is None or configuration.is_deleted:
        raise AgentNotFound("Agent not found")
      return (await self._preview_configurations([configuration]))[0]

  async def history_configurations(self) -> dict[str, AgentConfiguration]:
    agents, _ = await self._store.list_agents()
    return {agent.id: agent for agent in agents}

  async def require_available(self, agent_id: str) -> None:
    configuration = await self._store.get_agent(agent_id)
    if configuration is None or configuration.is_deleted:
      raise AgentUnavailable("所属智能体已删除，无法继续执行")
