"""智能体配置的唯一来源为 config.json；直接构造配置时使用显式内存配置。"""

import asyncio

from shikigen.app_config import AppConfig
from shikigen.contracts.agents import (
  AgentConfiguration,
  AgentConfigurationUnavailable,
  AgentLibraryConfig,
)
from shikigen.persistence.config_file import (
  configuration_lock,
  read_configuration,
)


class AgentStore:
  def __init__(self, config: AppConfig):
    self._config = config
    self._path = config.source_path
    self._file_lock = configuration_lock(self._path) if self._path else None

  def _read_document(self) -> AgentLibraryConfig:
    assert self._path is not None
    try:
      raw = read_configuration(self._path)
      library = raw.get("agent_library")
      if library is None:
        raise AgentConfigurationUnavailable("智能体配置尚未初始化")
      return AgentLibraryConfig.model_validate(library)
    except (OSError, ValueError, UnicodeError):
      raise AgentConfigurationUnavailable(
        "无法读取有效的智能体配置，请修复配置文件后重试"
      ) from None

  def _read(self) -> AgentLibraryConfig:
    if self._path is None:
      if self._config.agent_library is None:
        raise AgentConfigurationUnavailable("智能体配置尚未初始化")
      return self._config.agent_library
    assert self._file_lock is not None
    with self._file_lock:
      return self._read_document()

  async def list_agents(self) -> tuple[list[AgentConfiguration], str | None]:
    library = await asyncio.to_thread(self._read)
    return library.agents, library.default_agent_id

  async def get_agent(self, agent_id: str) -> AgentConfiguration | None:
    agents, _ = await self.list_agents()
    return next((agent for agent in agents if agent.id == agent_id), None)
