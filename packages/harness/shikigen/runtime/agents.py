"""智能体配置读写与单次运行装配；不替换共享 Runtime。"""

import asyncio
from contextlib import asynccontextmanager
from typing import Any, Literal
from uuid import uuid4

from langchain_core.utils.function_calling import convert_to_openai_tool

from shikigen.app_config import AppConfig
from shikigen.contracts.agents import (
  AgentCatalog,
  AgentConfiguration,
  AgentConfigurationRead,
  AgentCreate,
  AgentDetail,
  AgentEdit,
  AgentLibraryConfig,
  AgentNotFound,
  AgentPreview,
  AgentUnavailable,
)
from shikigen.contracts.events import ApprovalRequired
from shikigen.contracts.tool_catalog import ToolCatalogRead, ToolPreview, ToolReference
from shikigen.core.approval import APPROVAL_POLICY, build_approval_middleware
from shikigen.core.tool_assembly import create_builtin_registry
from shikigen.core.tool_registry import ToolRegistry
from shikigen.middleware.goal_middleware import DEFAULT_MAX_CONTINUATIONS
from shikigen.persistence.agent_store import AgentLibrarySnapshot, AgentStore
from shikigen.tools.catalog import ToolCatalog
from shikigen.tools.tool_library import ToolLibrary, ToolLibraryError


class AgentService:
  def __init__(
    self,
    store: AgentStore,
    config: AppConfig,
    tool_registry: ToolRegistry | None = None,
    *,
    tool_catalog: ToolCatalog,
    tool_library: ToolLibrary | None = None,
    graph_factory,
    checkpointer=None,
  ):
    self._store = store
    self._admission_lock = asyncio.Lock()
    self._config = config
    self._tool_library = tool_library
    self._tool_catalog = tool_catalog
    self._graph_factory = graph_factory
    self._checkpointer = checkpointer
    self._runtime_tool_registry = (
      tool_registry if tool_registry is not None else create_builtin_registry()
    )

  @asynccontextmanager
  async def coordinate_execution(self):
    """配置变化与新执行的校验、接收提交互斥；不覆盖后台执行。"""
    async with self._admission_lock:
      yield

  @staticmethod
  def _require_configuration(
    library: AgentLibraryConfig,
    agent_id: str,
    *,
    purpose: Literal[
      "configuration", "new_execution", "continuation"
    ] = "configuration",
  ) -> AgentConfiguration:
    """统一查找配置，并按用途检查存在、删除与启用状态。"""
    configuration = next(
      (agent for agent in library.agents if agent.id == agent_id), None
    )
    if configuration is None or configuration.is_deleted:
      if purpose == "new_execution":
        raise AgentUnavailable("所选智能体不存在或已删除")
      if purpose == "continuation":
        raise AgentUnavailable("所属智能体已删除，无法继续执行")
      raise AgentNotFound("Agent not found")
    if purpose == "new_execution" and not configuration.is_enabled:
      raise AgentUnavailable("所选智能体已停用")
    return configuration

  async def _build_previews(
    self, configurations: list[AgentConfiguration]
  ) -> list[AgentPreview]:
    tool_catalog = (
      await self._tool_catalog.list_tools()
      if any(configuration.tools for configuration in configurations)
      else ToolCatalogRead(data=[])
    )
    tool_previews = {(tool.catalog, tool.id): tool for tool in tool_catalog.data}

    def get_tool_preview(reference: ToolReference) -> ToolPreview:
      preview = tool_previews.get((reference.catalog, reference.id))
      if preview is not None:
        return preview
      reason = (
        "内置工具不存在；MCP 工具请从工具库选择"
        if reference.catalog == "runtime"
        else tool_catalog.unavailable_reason or "工具已删除"
      )
      return ToolPreview(**reference.model_dump(), unavailable_reason=reason)

    return [
      AgentPreview(
        **configuration.model_dump(exclude={"tools", "model_name"}),
        tools=[get_tool_preview(reference) for reference in configuration.tools],
        model_name=configuration.model_name or self._config.model.default,
        model_provider=self._config.model.provider,
        approval_tools=sorted(
          tool_name for tool_name, policy in APPROVAL_POLICY.items() if policy
        ),
        goal_max_continuations=DEFAULT_MAX_CONTINUATIONS,
      )
      for configuration in configurations
    ]

  async def _build_catalog(self, snapshot: AgentLibrarySnapshot) -> AgentCatalog:
    return AgentCatalog(
      data=await self._build_previews(
        [agent for agent in snapshot.library.agents if not agent.is_deleted]
      ),
      default_agent_id=snapshot.library.default_agent_id,
      version=snapshot.version,
    )

  async def list_agents(self) -> AgentCatalog:
    return await self._build_catalog(await self._store.read_snapshot())

  async def get_agent(self, agent_id: str) -> AgentDetail:
    snapshot = await self._store.read_snapshot()
    configuration = self._require_configuration(snapshot.library, agent_id)
    preview = (await self._build_previews([configuration]))[0]
    return AgentDetail(
      configuration=configuration,
      version=snapshot.version,
      global_model_name=self._config.model.default,
      default_agent_id=snapshot.library.default_agent_id,
      preview=preview,
    )

  async def get_history_configurations(self) -> dict[str, AgentConfiguration]:
    snapshot = await self._store.read_snapshot()
    return {agent.id: agent for agent in snapshot.library.agents}

  async def get_default_agent_id(self) -> str | None:
    snapshot = await self._store.read_snapshot()
    return snapshot.library.default_agent_id

  async def resolve_agent(
    self,
    agent_id: str,
    *,
    purpose: Literal["new_execution", "continuation"],
  ) -> AgentConfiguration:
    """按指定身份与执行用途解析配置，不选择默认智能体。"""
    snapshot = await self._store.read_snapshot()
    return self._require_configuration(snapshot.library, agent_id, purpose=purpose)

  async def save_agent(
    self, agent_id: str, draft: AgentEdit, version: str
  ) -> AgentConfigurationRead:
    def replace_agent_configuration(library: AgentLibraryConfig) -> AgentLibraryConfig:
      configuration = self._require_configuration(library, agent_id)
      replacement = AgentConfiguration.model_validate(
        {**configuration.model_dump(), **draft.model_dump(exclude_unset=True)}
      )
      self._require_nondefault_for_disable(library, replacement)
      return library.model_copy(
        update={
          "agents": [
            replacement if agent.id == agent_id else agent for agent in library.agents
          ]
        }
      )

    async with self.coordinate_execution():
      snapshot = await self._store.update_configuration(
        version, replace_agent_configuration
      )
    return AgentConfigurationRead(
      configuration=self._require_configuration(snapshot.library, agent_id),
      version=snapshot.version,
      global_model_name=self._config.model.default,
      default_agent_id=snapshot.library.default_agent_id,
    )

  @staticmethod
  def _require_nondefault_for_disable(
    library: AgentLibraryConfig, configuration: AgentConfiguration
  ) -> None:
    if library.default_agent_id == configuration.id and not configuration.is_enabled:
      raise AgentUnavailable("默认智能体不能停用，请先切换默认智能体")

  async def set_default_agent(self, agent_id: str, version: str) -> AgentCatalog:
    def change_default(library: AgentLibraryConfig) -> AgentLibraryConfig:
      self._require_configuration(library, agent_id, purpose="new_execution")
      return library.model_copy(update={"default_agent_id": agent_id})

    async with self.coordinate_execution():
      snapshot = await self._store.update_configuration(version, change_default)
    return await self._build_catalog(snapshot)

  async def set_agent_enabled(
    self, agent_id: str, is_enabled: bool, version: str
  ) -> AgentCatalog:
    def change_availability(library: AgentLibraryConfig) -> AgentLibraryConfig:
      configuration = self._require_configuration(library, agent_id)
      replacement = configuration.model_copy(update={"is_enabled": is_enabled})
      self._require_nondefault_for_disable(library, replacement)
      return library.model_copy(
        update={
          "agents": [
            replacement if agent.id == agent_id else agent for agent in library.agents
          ]
        }
      )

    async with self.coordinate_execution():
      snapshot = await self._store.update_configuration(version, change_availability)
    return await self._build_catalog(snapshot)

  async def create_agent(self, draft: AgentCreate) -> str:
    agent_id = str(uuid4())

    def append_agent_configuration(library: AgentLibraryConfig) -> AgentLibraryConfig:
      if draft.source_agent_id is None:
        configuration = AgentConfiguration(
          id=agent_id,
          is_builtin=False,
          delegation_enabled=False,
          **draft.configuration.model_dump(),
        )
      else:
        source = self._require_configuration(library, draft.source_agent_id)
        configuration = AgentConfiguration.model_validate(
          {
            **source.model_dump(),
            **draft.configuration.model_dump(exclude_unset=True),
            "id": agent_id,
            "is_builtin": False,
            "is_deleted": False,
          }
        )
      return library.model_copy(update={"agents": [*library.agents, configuration]})

    await self._store.update_configuration(draft.version, append_agent_configuration)
    return agent_id

  async def _assemble_tools(
    self, references: list[ToolReference]
  ) -> tuple[ToolRegistry, dict[str, dict[str, Any]]]:
    """按引用顺序获取工具，同时完成注册与审批绑定。"""
    tool_registry = ToolRegistry()
    bindings = {}
    for reference in references:
      if reference.catalog == "tool_library":
        if self._tool_library is None:
          raise AgentUnavailable("工具库不可用")
        try:
          (tool,) = await self._tool_library.build_tools([reference.id])
        except ToolLibraryError as error:
          raise AgentUnavailable(f"所选工具不可用：{error}") from None
        classification = tool.classification
      else:
        tool = self._runtime_tool_registry.tools.get(reference.id)
        if tool is None:
          raise AgentUnavailable(f"所选工具不存在：{reference.name}")
        classification = self._runtime_tool_registry.get_classification(reference.id)
        if classification.kind != "native":
          raise AgentUnavailable("MCP 工具请先加入工具库再选择")

      if tool.name in tool_registry.tools:
        raise AgentUnavailable(f"工具调用名称冲突：{tool.name}")
      tool_registry.register(
        tool, tool_kind=classification.kind, tool_tags=classification.tags
      )
      bindings[tool.name] = {
        "tool_reference": {"catalog": reference.catalog, "id": reference.id},
        "input_schema": convert_to_openai_tool(tool)["function"]["parameters"],
      }
    return tool_registry, bindings

  async def create_run_agent(
    self, agent_id: str, *, pending_approval: ApprovalRequired | None = None
  ):
    snapshot = await self._store.read_snapshot()
    configuration = self._require_configuration(snapshot.library, agent_id)
    config = self._config.model_copy(
      update={
        "model": self._config.model.model_copy(
          update={"default": configuration.model_name or self._config.model.default}
        )
      }
    )
    tool_registry, bindings = await self._assemble_tools(configuration.tools)
    if pending_approval is not None:
      for pending_interrupt in pending_approval.interrupts:
        value = pending_interrupt.value
        actions = value.get("action_requests", []) if isinstance(value, dict) else []
        if not isinstance(actions, list) or not actions:
          raise AgentUnavailable("待审批动作缺少可核对的工具身份")
        for action in actions:
          if not isinstance(action, dict) or not isinstance(action.get("name"), str):
            raise AgentUnavailable("待审批动作缺少可核对的工具身份")
          binding = bindings.get(action["name"])
          if (
            binding is None or action.get("tool_reference") != binding["tool_reference"]
          ):
            raise AgentUnavailable("待审批工具的身份或选择已变化，无法继续原动作")
    return await self._graph_factory(
      config=config,
      tool_registry=tool_registry,
      middlewares=[
        build_approval_middleware(tool_registry.names, tool_bindings=bindings)
      ],
      checkpointer=self._checkpointer,
      system_prompt=configuration.system_prompt,
      delegation_enabled=configuration.delegation_enabled,
    )
