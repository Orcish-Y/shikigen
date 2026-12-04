"""Thread 创建与会话历史查询；供 HTTP 和普通 Python 入口共同使用。"""

import logging
import uuid

from shikigen.contracts.agents import AgentConfigurationUnavailable, AgentUnavailable
from shikigen.contracts.runs import ThreadMessage, ThreadNotFound
from shikigen.contracts.threads import ThreadPage
from shikigen.persistence import ChatStore
from shikigen.persistence.database import committed_query
from shikigen.runtime.agents import AgentService
from shikigen.runtime.lifecycle import ApplicationLifecycle

logger = logging.getLogger(__name__)


class ThreadService:
  def __init__(
    self,
    *,
    store: ChatStore,
    lifecycle: ApplicationLifecycle,
    agent_service: AgentService,
  ) -> None:
    self._store = store
    self._lifecycle = lifecycle
    self._agent_service = agent_service

  async def create_thread(
    self,
    *,
    user_id: str | None = None,
    title: str | None = None,
    agent_id: str | None = None,
  ) -> str:
    async def create() -> str:
      async with self._agent_service.coordinate_execution():
        resolved_agent_id = (
          agent_id
          if agent_id is not None
          else await self._agent_service.get_default_agent_id()
        )
        if resolved_agent_id is None:
          raise AgentUnavailable("未指定默认智能体，请选择智能体")
        configuration = await self._agent_service.resolve_agent(
          resolved_agent_id, purpose="new_execution"
        )
        thread_id = uuid.uuid4().hex
        await self._store.create_thread(
          thread_id, user_id=user_id, title=title, agent_id=configuration.id
        )
        return thread_id

    return await self._lifecycle.accept(create())

  async def list_threads(self, *, limit: int, cursor: str | None = None) -> ThreadPage:
    with committed_query():
      try:
        configurations = await self._agent_service.get_history_configurations()
      except AgentConfigurationUnavailable:
        # 归属 ID 与聊天事实仍可读；名称未知时不猜测或改绑智能体。
        logger.warning("thread_agent_configuration_unavailable")
        configurations = {}
      page = await self._store.list_threads(limit=limit, cursor=cursor)
      for thread in page["data"]:
        configuration = configurations.get(thread["agent_id"] or "")
        if configuration is not None:
          thread["agent_name"] = configuration.name
          thread["agent_icon"] = configuration.icon
          thread["agent_is_deleted"] = configuration.is_deleted
      return page

  async def list_thread_messages(self, thread_id: str) -> list[ThreadMessage]:
    with committed_query():
      if not await self._store.thread_exists(thread_id):
        raise ThreadNotFound("Thread not found")
      return await self._store.list_thread_history(thread_id)
