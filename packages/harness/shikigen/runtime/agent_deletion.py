"""协调智能体软删除、运行接收和待审批运行的收尾。"""

import sqlite3

from shikigen.contracts.agents import AgentConfigurationUnavailable, AgentUnavailable
from shikigen.contracts.runs import (
  ActiveRun,
  InvalidRunState,
  QueryUnavailable,
  RecoveryUnavailable,
  RunStatus,
  StorageConflict,
)
from shikigen.runtime.agents import AgentService
from shikigen.runtime.lifecycle import ApplicationLifecycle
from shikigen.runtime.runs import RunService


class AgentDeletion:
  def __init__(
    self,
    agent_service: AgentService,
    runs: RunService,
    lifecycle: ApplicationLifecycle,
  ) -> None:
    self._agents = agent_service
    self._runs = runs
    self._lifecycle = lifecycle

  async def delete_agent(self, agent_id: str, version: str) -> None:
    await self._lifecycle.accept(self._delete_agent(agent_id, version))

  async def _find_waiting_runs(self, agent_id: str, version: str) -> list[ActiveRun]:
    await self._agents.validate_agent_deletion(agent_id, version)
    active_runs = await self._runs.list_active_runs_for_agent(agent_id)
    if any(run.status is RunStatus.RUNNING for run in active_runs):
      raise AgentUnavailable("智能体有运行中的任务，请结束或取消任务后再删除")
    return active_runs

  async def _delete_agent(self, agent_id: str, version: str) -> None:
    async with self._agents.coordinate_execution():
      waiting_runs = await self._find_waiting_runs(agent_id, version)

    while True:
      locked_thread_ids = {run.thread_id for run in waiting_runs}
      # 与发送及审批继续同序获取会话锁、智能体接收锁。
      async with self._runs.coordinate_threads(locked_thread_ids):
        async with self._agents.coordinate_execution():
          waiting_runs = await self._find_waiting_runs(agent_id, version)
          if any(run.thread_id not in locked_thread_ids for run in waiting_runs):
            continue
          for run in waiting_runs:
            await self._cancel_approval(run)
          try:
            await self._agents.mark_agent_deleted(agent_id, version)
          except (StorageConflict, AgentConfigurationUnavailable) as error:
            if not waiting_runs:
              raise
            raise type(error)(
              f"{error}。待审批运行已取消，请读取最新状态核实"
            ) from error
          return

  async def _cancel_approval(self, run: ActiveRun) -> None:
    try:
      await self._runs.cancel_run_in_locked_thread(run.thread_id, run.run_id)
    except (InvalidRunState, QueryUnavailable, sqlite3.DatabaseError, OSError) as error:
      raise RecoveryUnavailable(
        "待审批运行收尾失败，请读取运行状态核实后再试"
      ) from error
