"""编辑器所属临时测试：私有存储、运行接收与可等待的资源释放。"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from shikigen.app_config import AppConfig
from shikigen.contracts.agent_tests import (
  AgentTestApprovalSubmission,
  AgentTestSend,
  AgentTestUnavailable,
)
from shikigen.contracts.agents import AgentRunConfiguration
from shikigen.contracts.runs import (
  ApprovalConfigurationConflict,
  RunNotFound,
  StorageConflict,
)
from shikigen.core.agent import create_lead_agent
from shikigen.core.execution import ExecutionRegistry, RunExecution
from shikigen.persistence.agent_store import AgentStore
from shikigen.persistence.chat_store import ChatStore
from shikigen.runtime.agents import AgentService
from shikigen.runtime.lifecycle import ApplicationLifecycle
from shikigen.runtime.run_events import RunEventIngestor
from shikigen.runtime.run_execution import RunExecutionCoordinator
from shikigen.runtime.run_observation import RunObservation
from shikigen.runtime.run_transitions import RunTransitions
from shikigen.runtime.runs import RunService
from shikigen.tools.tool_library import ToolLibrary


@dataclass(frozen=True, slots=True)
class AgentTestRunConfiguration:
  run_id: str
  configuration: AgentRunConfiguration


class AgentTestSession:
  def __init__(self, config: AppConfig, store: ChatStore, library: ToolLibrary):
    self.test_session_id = uuid4().hex
    self.thread_id = uuid4().hex
    self.store = store
    self.lock = asyncio.Lock()
    self.is_closing = False
    self.close_task: asyncio.Task | None = None
    self._is_run_cleanup_complete = False
    self.run_configuration: AgentTestRunConfiguration | None = None
    self.checkpointer = InMemorySaver()
    executions = ExecutionRegistry()
    ingestor = RunEventIngestor(store, executions)
    transitions = RunTransitions(store, message_ingestor=ingestor)
    coordinator = RunExecutionCoordinator(
      executions, transitions, ingestor, store=store, checkpointer=self.checkpointer
    )
    self.lifecycle = ApplicationLifecycle(coordinator)
    agents = AgentService(
      store=AgentStore(config),
      config=config,
      run_agent_factory=partial(
        create_lead_agent, tool_library=library, checkpointer=self.checkpointer
      ),
    )
    self.runs = RunService(
      store=store,
      executions=executions,
      lifecycle=self.lifecycle,
      transitions=transitions,
      coordinator=coordinator,
      agent_service=agents,
      checkpointer=self.checkpointer,
    )

  def require_active(self):
    if self.is_closing:
      raise StorageConflict("测试正在结束，请等待收尾")

  async def close(self):
    self.is_closing = True
    if (
      self.close_task is None
      or self.close_task.cancelled()
      or (self.close_task.done() and self.close_task.exception())
    ):
      self.close_task = asyncio.create_task(self._close())
    await asyncio.shield(self.close_task)

  async def _close(self):
    async with self.lock:
      if not self._is_run_cleanup_complete:
        for run in await self.store.list_nonterminal_runs():
          await self.runs.cancel_run(self.thread_id, run["id"])
        await self.lifecycle.shutdown()
        self._is_run_cleanup_complete = True
      await self.checkpointer.adelete_thread(self.thread_id)
      await self.store.close()


class AgentTestService:
  def __init__(self, config: AppConfig, library: ToolLibrary):
    self._config = config
    self._library = library
    self._sessions: dict[str, AgentTestSession] = {}
    self._is_closing = False
    self._operations: set[asyncio.Task] = set()
    self._creation_lock = asyncio.Lock()

  async def accept(self, operation):
    """客户端断开不撤销已接收的测试操作。"""
    if self._is_closing:
      operation.close()
      raise StorageConflict("应用正在结束测试")
    task = asyncio.create_task(operation)
    self._operations.add(task)

    def finish_operation(operation_task):
      self._operations.discard(operation_task)
      if not operation_task.cancelled():
        operation_task.exception()

    task.add_done_callback(finish_operation)
    try:
      return await asyncio.shield(task)
    finally:
      if task.done() and not task.cancelled():
        task.exception()

  async def create(self) -> AgentTestSession:
    async with self._creation_lock:
      store = await ChatStore.open_private_memory()
      try:
        session = AgentTestSession(self._config, store, self._library)
        await store.create_thread(session.thread_id)
      except BaseException:
        await store.close()
        raise
      self._sessions[session.test_session_id] = session
      return session

  @asynccontextmanager
  async def borrow(self, test_session_id: str) -> AsyncIterator[AgentTestSession]:
    session = self._sessions.get(test_session_id)
    if session is None:
      raise AgentTestUnavailable("测试不存在或已结束")
    session.require_active()
    async with session.lock:
      session.require_active()
      yield session

  async def start_run(
    self, test_session_id: str, request: AgentTestSend
  ) -> RunExecution:
    async with self.borrow(test_session_id) as session:
      run_configuration = AgentRunConfiguration.from_configuration(request.draft)
      execution = await session.runs.start_run(
        session.thread_id,
        request.message,
        run_configuration=run_configuration,
      )
      session.run_configuration = AgentTestRunConfiguration(
        execution.run_id, run_configuration
      )
      return execution

  async def resume_run(
    self, test_session_id: str, run_id: str, submission: AgentTestApprovalSubmission
  ) -> RunObservation:
    resume_result = await self.accept(
      self._resume_run(test_session_id, run_id, submission)
    )
    if isinstance(resume_result, RunExecution):
      return RunObservation.from_execution(resume_result)
    return resume_result

  async def _resume_run(
    self, test_session_id: str, run_id: str, submission: AgentTestApprovalSubmission
  ) -> RunExecution | RunObservation:
    async with self.borrow(test_session_id) as session:
      run_configuration = session.run_configuration
      if run_configuration is None or run_configuration.run_id != run_id:
        raise RunNotFound("测试运行不存在或已结束")
      try:
        return await session.runs.resume_run(
          session.thread_id,
          run_id,
          submission.responses,
          run_configuration=run_configuration.configuration,
          expected_checkpoint_id=submission.checkpoint_id,
        )
      except ApprovalConfigurationConflict:
        run = await session.runs.get_run_snapshot(session.thread_id, run_id)
        return await RunObservation.rebuild(run, store=session.store)

  async def close(self, test_session_id: str):
    session = self._sessions.get(test_session_id)
    if session is None:
      return
    await session.close()
    self._sessions.pop(test_session_id, None)

  async def close_remaining(self) -> None:
    async with self._creation_lock:
      test_session_ids = tuple(self._sessions)
      for session in self._sessions.values():
        session.is_closing = True
    close_results = await asyncio.gather(
      *(self.close(test_session_id) for test_session_id in test_session_ids),
      return_exceptions=True,
    )
    for close_result in close_results:
      if isinstance(close_result, BaseException):
        raise close_result

  async def shutdown(self):
    self._is_closing = True
    await asyncio.gather(*tuple(self._operations), return_exceptions=True)
    await self.close_remaining()
