"""单进程启动协调：恢复持久状态，不自动重放 Graph 或工具。"""

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Any, Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import ValidationError

from shikigen.checkpoint.finalization import finish_checkpoint
from shikigen.contracts.agents import (
  AgentConfigurationUnavailable,
  AgentDisabled,
  AgentNotFound,
  AgentRunConfiguration,
  AgentUnavailable,
)
from shikigen.contracts.events import ApprovalRequired
from shikigen.contracts.runs import (
  ApprovalConfigurationConflict,
  ApprovalConflict,
  InvalidRunState,
  QueryUnavailable,
  RecoveryUnavailable,
  RunNotFound,
  RunSnapshot,
  RunStatus,
)
from shikigen.core.approval import validate_tool_bindings
from shikigen.core.execution import ExecutionRegistry
from shikigen.core.graph_pause import (
  GraphPauseCollector,
  InvalidCheckpoint,
  graph_signature,
)
from shikigen.persistence import ChatStore
from shikigen.persistence.database import temporary_storage_error
from shikigen.runtime.agents import AgentService
from shikigen.runtime.run_consistency import (
  validate_run_checkpoint_consistency,
  validate_run_event_consistency,
)

if TYPE_CHECKING:
  from shikigen.runtime.run_transitions import RunTransitions

logger = logging.getLogger(__name__)


class RunRecoveryCoordinator:
  """启动扫描在接收操作前调用；运行中校验由 RunService 的 Thread 锁串行化。

  已读数据解码失败或结构矛盾属于损坏。存储 I/O、锁等可恢复故障保留原状态，
  启动时重试；请求时抛 RecoveryUnavailable。其他异常保留堆栈并原样传播。
  """

  def __init__(
    self,
    *,
    agent_service: AgentService,
    store: ChatStore,
    executions: ExecutionRegistry,
    transitions: "RunTransitions",
    checkpointer: BaseCheckpointSaver | None = None,
  ) -> None:
    self._agent_service = agent_service
    self._store = store
    self._executions = executions
    self._transitions = transitions
    self._checkpointer = checkpointer

  async def _fail_run(
    self,
    expected: RunSnapshot,
    error_code: str,
    message: str,
    *,
    approval: ApprovalRequired | None = None,
  ) -> RunSnapshot:
    if await self._store.get_run(expected["id"], expected["thread_id"]) != expected:
      return await self._transitions.fail_recovery(
        expected, error_code, message, approval=approval
      )
    checkpoint_error = None
    try:
      await finish_checkpoint(
        self._checkpointer,
        thread_id=expected["thread_id"],
        run_id=expected["id"],
        status="error",
      )
    except Exception as error:
      checkpoint_error = error
      logger.exception("checkpoint_finalization_failed run_id=%s", expected["id"])
    run = await self._transitions.fail_recovery(
      expected, error_code, message, approval=approval
    )
    await validate_run_event_consistency(
      self._store,
      thread_id=expected["thread_id"],
      run_id=expected["id"],
    )
    await validate_run_checkpoint_consistency(
      self._store,
      self._checkpointer,
      thread_id=expected["thread_id"],
      run_id=expected["id"],
    )
    if checkpoint_error is not None:
      raise RecoveryUnavailable(
        "checkpoint 收尾未完成，Run 的错误事实已保留"
      ) from checkpoint_error
    return run

  async def reconcile_all(self, *, retry_delay: float = 1.0) -> None:
    """每轮继续检查其他 Run；依赖故障延迟重试，取消直接传播。"""
    while True:
      retry = False
      try:
        runs = await self._store.list_nonterminal_runs()
      except Exception as error:
        if not temporary_storage_error(error):
          logger.exception("recovery_scan_failed")
          raise
        logger.warning(
          "recovery_scan_unavailable error_type=%s", type(error).__name__, exc_info=True
        )
        runs, retry = [], True
      for run in runs:
        try:
          await self.reconcile_run(run["thread_id"], run["id"])
        except AgentConfigurationUnavailable:
          # 配置可修复；不让一个待审批任务阻塞应用启动和历史阅读。
          logger.warning("approval_configuration_unavailable run_id=%s", run["id"])
        except RecoveryUnavailable:
          retry = True
      if not retry:
        return
      logger.warning("recovery_retry delay=%s", retry_delay)
      await asyncio.sleep(retry_delay)

  async def reconcile_run(self, thread_id: str, run_id: str) -> RunSnapshot:
    try:
      return await self._reconcile_run(thread_id, run_id)
    except RunNotFound:
      raise
    except AgentConfigurationUnavailable:
      raise
    except Exception as error:
      if not isinstance(error, QueryUnavailable) and not temporary_storage_error(error):
        logger.exception("recovery_failed thread_id=%s run_id=%s", thread_id, run_id)
        raise
      logger.warning(
        "recovery_unavailable thread_id=%s run_id=%s error_type=%s",
        thread_id,
        run_id,
        type(error).__name__,
        exc_info=True,
      )
      raise RecoveryUnavailable("Run recovery unavailable; retry later") from error

  async def prepare_resume(
    self,
    run: RunSnapshot,
    *,
    purpose: Literal["configuration", "continuation"] = "continuation",
    run_configuration: AgentRunConfiguration | None = None,
    expected_checkpoint_id: str | None = None,
  ) -> tuple[Any, ApprovalRequired]:
    """一次读取、一次装配；共享启动检查与审批接收的兼容性规则。"""
    required = None
    try:
      required = await self._read_pending_approval(run)
      if (
        expected_checkpoint_id is not None
        and required.checkpoint.configurable.checkpoint_id != expected_checkpoint_id
      ):
        raise ApprovalConflict("审批请求已变化，无法提交这组决策")
      if run_configuration is None:
        agent_id = await self._store.get_thread_agent_id(run["thread_id"])
        if agent_id is None:
          raise AgentUnavailable("会话尚未关联智能体，无法装配执行")
        configuration = await self._agent_service.resolve_agent(
          agent_id, purpose=purpose
        )
        run_configuration = AgentRunConfiguration.from_configuration(configuration)
      assembly = await self._agent_service.create_run_agent(run_configuration)
      validate_tool_bindings(
        required,
        assembly.tool_bindings,
        assembly.subagent_tools,
      )
      agent = assembly.agent
      if (
        required.graph_signature is not None
        and required.graph_signature != graph_signature(agent)
      ):
        raise AgentUnavailable("checkpoint 对应的执行图结构已变化")
      collector = GraphPauseCollector(run["thread_id"])
      collector.checkpoint = required.checkpoint.model_dump(mode="json")
      pause = await collector.read_pause(agent)
      if pause is None or (
        {entry["id"]: entry for entry in pause.interrupts}
        != {entry.id: entry.model_dump(mode="json") for entry in required.interrupts}
      ):
        raise InvalidCheckpoint("Persisted approval does not match its checkpoint")
      return agent, required
    except (AgentDisabled, AgentConfigurationUnavailable):
      raise
    except (AgentUnavailable, AgentNotFound) as error:
      code, message = "configuration_incompatible", f"配置变化，无法继续原审批：{error}"
    except (InvalidCheckpoint, json.JSONDecodeError) as error:
      # 已读 JSON/审批坐标或 checkpoint 结构损坏，与配置不可读分别处理。
      code, message = "approval_state_corrupt", "原审批与 checkpoint 不一致，无法继续"
      logger.warning("approval_checkpoint_corrupt", exc_info=error)
    except Exception as error:
      if isinstance(error, QueryUnavailable) or temporary_storage_error(error):
        raise RecoveryUnavailable("审批配置或存储暂不可读，请稍后核实重试") from error
      raise
    try:
      await self._fail_run(run, code, message, approval=required)
    except Exception as error:
      if temporary_storage_error(error):
        raise RecoveryUnavailable("无法提交审批失效状态，请稍后核实重试") from error
      raise
    if code == "approval_state_corrupt":
      raise InvalidRunState(message)
    raise ApprovalConfigurationConflict(message)

  async def _read_pending_approval(self, run: RunSnapshot) -> ApprovalRequired:
    history = await self._store.list_run_events(run["thread_id"], run["id"])
    pending = next((e for e in reversed(history) if e["category"] == "approval"), None)
    if pending is None or pending["event_type"] != "approval_required":
      raise InvalidCheckpoint("Missing pending approval")
    try:
      required = ApprovalRequired.model_validate(pending["content"])
    except ValidationError as error:
      raise InvalidCheckpoint("Invalid persisted approval") from error
    coordinate = required.checkpoint.configurable
    if coordinate.thread_id != run["thread_id"] or coordinate.checkpoint_ns:
      raise InvalidCheckpoint("Foreign approval checkpoint")
    lifecycle = next(
      (e for e in reversed(history) if e["category"] == "lifecycle"), None
    )
    if (
      lifecycle is None
      or lifecycle["event_type"] != "run_interrupted"
      or lifecycle["seq"] <= pending["seq"]
    ):
      raise InvalidCheckpoint("Missing matching interruption fact")
    return required

  async def _reconcile_run(self, thread_id: str, run_id: str) -> RunSnapshot:
    run = await self._store.get_run(run_id, thread_id)
    if run is None:
      raise RunNotFound("Run not found")
    if RunStatus(run["status"]).terminal:
      return run
    if run["status"] == "running":
      if self._executions.get(thread_id, run_id) is not None:
        return run
      code, message = "invocation_lost", "Local execution was lost before settlement"
    else:
      try:
        await self.prepare_resume(run, purpose="configuration")
      except RecoveryUnavailable:
        raise
      except (ApprovalConflict, InvalidRunState):
        updated = await self._store.get_run(run_id, thread_id)
        assert updated is not None
        return updated
      return run
    updated = await self._fail_run(run, code, message)
    logger.warning("%s thread_id=%s run_id=%s", code, thread_id, run_id)
    return updated
