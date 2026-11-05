"""Thread 创建与会话历史查询；供 HTTP 和普通 Python 入口共同使用。"""

import uuid

from shikigen.contracts.agents import BUILTIN_AGENT_ID
from shikigen.contracts.runs import ThreadMessage, ThreadNotFound
from shikigen.contracts.threads import ThreadPage
from shikigen.persistence import ChatStore
from shikigen.persistence.database import committed_query
from shikigen.runtime.agents import AgentService
from shikigen.runtime.lifecycle import ApplicationLifecycle


class ThreadService:
  def __init__(
    self, *, store: ChatStore, lifecycle: ApplicationLifecycle, agents: AgentService
  ) -> None:
    self._store = store
    self._lifecycle = lifecycle
    self._agents = agents

  async def create_thread(
    self,
    *,
    user_id: str | None = None,
    title: str | None = None,
  ) -> str:
    async def create() -> str:
      await self._agents.require_available(BUILTIN_AGENT_ID)
      thread_id = uuid.uuid4().hex
      await self._store.create_thread(
        thread_id, user_id=user_id, title=title, agent_id=BUILTIN_AGENT_ID
      )
      return thread_id

    return await self._lifecycle.accept(create())

  async def list_threads(self, *, limit: int, cursor: str | None = None) -> ThreadPage:
    with committed_query():
      configurations = await self._agents.get_history_configurations()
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
