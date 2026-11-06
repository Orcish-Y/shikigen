"""智能体配置快照与原子更新；不承担单个智能体的业务查询。"""

import asyncio
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from threading import RLock

from pydantic import ValidationError

from shikigen.app_config import AppConfig
from shikigen.contracts.agents import (
  AgentConfigurationUnavailable,
  AgentLibraryConfig,
)
from shikigen.contracts.runs import StorageConflict
from shikigen.persistence.config_file import (
  configuration_lock,
  read_configuration,
  write_configuration,
)


@dataclass(frozen=True, slots=True)
class AgentLibrarySnapshot:
  """单次读取取得的独立配置及对应版本。"""

  library: AgentLibraryConfig
  version: str


class AgentStore:
  """文件与显式内存配置共用快照隔离、版本检查和更新接口。"""

  def __init__(self, config: AppConfig):
    self._config = config
    self._path = config.source_path
    self._file_lock = configuration_lock(self._path) if self._path else RLock()

  def _read_document(self) -> tuple[dict | None, AgentLibrarySnapshot]:
    """调用方持锁；一次读取同时取得原文、配置和对应版本。"""
    if self._path is None:
      if self._config.agent_library is None:
        raise AgentConfigurationUnavailable("智能体配置尚未初始化")
      library = self._config.agent_library.model_copy(deep=True)
      content = library.model_dump_json().encode("utf-8")
      document = None
    else:
      try:
        content, document = read_configuration(self._path)
        configuration = document.get("agent_library")
        if configuration is None:
          raise AgentConfigurationUnavailable("智能体配置尚未初始化")
        library = AgentLibraryConfig.model_validate(configuration)
      except ValidationError as error:
        reasons = "；".join(
          failure["msg"].removeprefix("Value error, ") for failure in error.errors()
        )
        raise AgentConfigurationUnavailable(f"智能体配置无效：{reasons}") from None
      except (OSError, ValueError, UnicodeError):
        raise AgentConfigurationUnavailable(
          "无法读取有效的智能体配置，请修复配置文件后重试"
        ) from None
    return document, AgentLibrarySnapshot(library, hashlib.sha256(content).hexdigest())

  def _read_snapshot(self) -> AgentLibrarySnapshot:
    with self._file_lock:
      return self._read_document()[1]

  async def read_snapshot(self) -> AgentLibrarySnapshot:
    return await asyncio.to_thread(self._read_snapshot)

  def _update_configuration(
    self,
    expected_version: str,
    transform_configuration: Callable[[AgentLibraryConfig], AgentLibraryConfig],
  ) -> AgentLibrarySnapshot:
    with self._file_lock:
      document, snapshot = self._read_document()
      if snapshot.version != expected_version:
        raise StorageConflict("配置已变化，草稿未提交，请重新读取后核对")
      replacement = AgentLibraryConfig.model_validate(
        transform_configuration(snapshot.library).model_dump()
      )
      if self._path is None:
        content = replacement.model_dump_json().encode("utf-8")
        self._config.agent_library = replacement.model_copy(deep=True)
      else:
        assert document is not None
        document["agent_library"] = replacement.model_dump(mode="json")
        try:
          content = write_configuration(self._path, document)
        except OSError as error:
          raise AgentConfigurationUnavailable("无法保存智能体配置") from error
      return AgentLibrarySnapshot(replacement, hashlib.sha256(content).hexdigest())

  async def update_configuration(
    self,
    expected_version: str,
    transform_configuration: Callable[[AgentLibraryConfig], AgentLibraryConfig],
  ) -> AgentLibrarySnapshot:
    """在同一锁内检查版本并更新；取消调用者也要等待已开始的文件提交。"""
    io_task = asyncio.create_task(
      asyncio.to_thread(
        self._update_configuration, expected_version, transform_configuration
      )
    )
    try:
      return await asyncio.shield(io_task)
    except asyncio.CancelledError:
      await asyncio.gather(io_task, return_exceptions=True)
      raise
