"""智能体配置读写与单次运行装配；不替换共享 Runtime。"""

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Literal
from uuid import uuid4

from shikigen.app_config import AppConfig
from shikigen.contracts.agents import (
  AgentConfiguration,
  AgentConfigurationDraft,
  AgentConfigurationRead,
  AgentCreate,
  AgentDisabled,
  AgentLibraryConfig,
  AgentNotFound,
  AgentRunConfiguration,
  AgentUnavailable,
)
from shikigen.contracts.runs import StorageConflict
from shikigen.core.agent_assembly import RunAgentAssembly
from shikigen.persistence.agent_store import AgentLibrarySnapshot, AgentStore


class AgentService:
  def __init__(
    self,
    store: AgentStore,
    config: AppConfig,
    *,
    run_agent_factory: Callable[..., Awaitable[RunAgentAssembly]],
  ):
    self._store = store
    self._admission_lock = asyncio.Lock()
    self._config = config
    self._run_agent_factory = run_agent_factory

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
    if purpose in {"new_execution", "continuation"} and not configuration.is_enabled:
      raise AgentDisabled("所选智能体已停用，请重新启用后执行，或取消已有运行")
    return configuration

  async def read_agent_library(self) -> AgentLibrarySnapshot:
    return await self._store.read_snapshot()

  def _configuration_read(
    self, snapshot: AgentLibrarySnapshot, agent_id: str
  ) -> AgentConfigurationRead:
    return AgentConfigurationRead(
      configuration=self._require_configuration(snapshot.library, agent_id),
      version=snapshot.version,
      global_model_name=self._config.model.default,
      default_agent_id=snapshot.library.default_agent_id,
    )

  async def get_agent_configuration(self, agent_id: str) -> AgentConfigurationRead:
    return self._configuration_read(await self._store.read_snapshot(), agent_id)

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
    purpose: Literal["configuration", "new_execution", "continuation"],
  ) -> AgentConfiguration:
    """按指定身份与执行用途解析配置，不选择默认智能体。"""
    snapshot = await self._store.read_snapshot()
    return self._require_configuration(snapshot.library, agent_id, purpose=purpose)

  async def save_agent(
    self, agent_id: str, draft: AgentConfigurationDraft, version: str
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
    return self._configuration_read(snapshot, agent_id)

  @staticmethod
  def _require_nondefault_for_disable(
    library: AgentLibraryConfig, configuration: AgentConfiguration
  ) -> None:
    if library.default_agent_id == configuration.id and not configuration.is_enabled:
      raise AgentUnavailable("默认智能体不能停用，请先切换默认智能体")

  async def set_default_agent(self, agent_id: str, version: str) -> None:
    def change_default(library: AgentLibraryConfig) -> AgentLibraryConfig:
      self._require_configuration(library, agent_id, purpose="new_execution")
      return library.model_copy(update={"default_agent_id": agent_id})

    async with self.coordinate_execution():
      await self._store.update_configuration(version, change_default)

  async def set_agent_enabled(
    self, agent_id: str, is_enabled: bool, version: str
  ) -> None:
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
      await self._store.update_configuration(version, change_availability)

  def _require_deletable_agent(
    self, library: AgentLibraryConfig, agent_id: str
  ) -> AgentConfiguration:
    configuration = self._require_configuration(library, agent_id)
    if configuration.is_builtin:
      raise AgentUnavailable("内置智能体不能删除")
    if library.default_agent_id == agent_id:
      raise AgentUnavailable("默认智能体不能删除，请先切换默认智能体")
    return configuration

  async def validate_agent_deletion(self, agent_id: str, version: str) -> None:
    """在接收锁内校验配置，先于任何关联运行的取消。"""
    snapshot = await self._store.read_snapshot()
    self._require_deletable_agent(snapshot.library, agent_id)
    if snapshot.version != version:
      raise StorageConflict("配置已变化，请重新读取后再确认删除")

  async def mark_agent_deleted(self, agent_id: str, version: str) -> None:
    """调用方持有智能体接收锁，并已完成关联待审批 Run 的收尾。"""

    def mark_deleted(library: AgentLibraryConfig) -> AgentLibraryConfig:
      configuration = self._require_deletable_agent(library, agent_id)
      replacement = configuration.model_copy(update={"is_deleted": True})
      return library.model_copy(
        update={
          "agents": [
            replacement if agent.id == agent_id else agent for agent in library.agents
          ]
        }
      )

    await self._store.update_configuration(version, mark_deleted)

  async def create_agent(self, draft: AgentCreate) -> str:
    agent_id = str(uuid4())

    def append_agent_configuration(library: AgentLibraryConfig) -> AgentLibraryConfig:
      if draft.source_agent_id is None:
        configuration = AgentConfiguration(
          id=agent_id,
          is_builtin=False,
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

  async def create_run_agent(
    self,
    run_configuration: AgentRunConfiguration,
  ) -> RunAgentAssembly:
    """准备本次有效配置，返回工厂装配的执行图和审批绑定。"""
    config = self._config.model_copy(
      update={
        "model": self._config.model.model_copy(
          update={"default": run_configuration.model_name or self._config.model.default}
        )
      }
    )
    return await self._run_agent_factory(
      config=config,
      tool_references=list(run_configuration.tool_references),
      system_prompt=run_configuration.system_prompt,
      delegation_enabled=run_configuration.delegation_enabled,
      auto_compaction_enabled=run_configuration.auto_compaction_enabled,
    )
