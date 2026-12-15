"""本地 invocation 的启动、结算发布、取消与回收。

Run 的创建／审批接受必须先提交。持久状态由注入的事务 module 决定；
此 module 独占提交后发布与关闭的协调规则，不依赖观察者回收执行。
"""

import asyncio
import logging
from collections.abc import Callable, Coroutine
from contextlib import nullcontext
from functools import partial
from typing import Any, Protocol
from weakref import WeakKeyDictionary

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from shikigen.callback_handler import TokenTracker
from shikigen.checkpoint.finalization import finish_checkpoint
from shikigen.contracts.runs import (
  CommittedEvent,
  CommittedRunState,
  ExecutionStopped,
  RecoveryUnavailable,
  RunSnapshot,
  RunStatus,
  RunWriteResult,
)
from shikigen.contracts.stream import UsageData
from shikigen.core.execution import (
  ExecutionOutcome,
  ExecutionReason,
  ExecutionRegistry,
  RunExecution,
)
from shikigen.core.loop import execute_agent_loop
from shikigen.persistence.chat_store import ChatStore
from shikigen.runtime.run_consistency import (
  validate_run_checkpoint_consistency,
  validate_run_event_consistency,
)
from shikigen.runtime.run_events import RunEventIngestor

logger = logging.getLogger(__name__)


class RunSettlement(Protocol):
  async def settle_execution(
    self,
    *,
    thread_id: str,
    run_id: str,
    outcome: ExecutionOutcome,
    error_code: str | None = None,
    invocation_seq: int | None = None,
    usage: UsageData | None = None,
  ) -> CommittedRunState:
    """原子提交状态、事实与用量；迟到结果必须服从已提交状态。"""
    ...

  async def cancel_run(
    self,
    *,
    thread_id: str,
    run_id: str,
  ) -> RunWriteResult:
    """原子取消；返回实际已提交的状态与本次新增事实。"""
    ...


class RunExecutionCoordinator:
  """持有本地执行的顺序约束；调用者只提交执行、取消或等待意图。

  Thread 业务排他由 RunService 串行化；这里的锁仅保护同一次 invocation
  的结算／取消提交、事实发布与关闭。shutdown 由应用在已接收操作完成后调用。
  """

  def __init__(
    self,
    registry: ExecutionRegistry,
    settlement: RunSettlement,
    ingestor: RunEventIngestor | None = None,
    *,
    store: ChatStore | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
  ) -> None:
    self._registry = registry
    self._settlement = settlement
    self._ingestor = ingestor
    self._store = store
    self._checkpointer = checkpointer
    self._locks: WeakKeyDictionary[RunExecution, asyncio.Lock] = WeakKeyDictionary()
    self._cleanups: set[asyncio.Task[None]] = set()
    self._settlements: set[asyncio.Task[None]] = set()

  def _lock(self, execution: RunExecution) -> asyncio.Lock:
    return self._locks.setdefault(execution, asyncio.Lock())

  async def start(
    self,
    *,
    agent: Any,
    message: HumanMessage | Command,
    thread_id: str,
    run_id: str,
    initial_events: tuple[CommittedEvent, ...] = (),
    checkpoint: dict | None = None,
  ) -> RunExecution:
    """接手已提交的 invocation，统一装配回调并补偿启动失败。"""
    return await self._launch(
      thread_id=thread_id,
      run_id=run_id,
      initial_events=initial_events,
      is_resume=isinstance(message, Command),
      perform_execution=lambda execution, invocation_seq: self._execute(
        execution, agent, message, checkpoint, initial_events, invocation_seq
      ),
    )

  async def settle_start_failure(
    self,
    *,
    error: Exception,
    thread_id: str,
    run_id: str,
    initial_events: tuple[CommittedEvent, ...],
  ) -> RunExecution:
    """接管已提交 Run 的 Agent 装配失败，沿用执行结算与重试规则。"""

    async def settle_failure(execution: RunExecution, invocation_seq: int | None):
      try:
        RunEventIngestor.publish(execution.stream, initial_events)
        await self._settle_outcome(
          execution,
          ExecutionOutcome(ExecutionReason.FAILED, error=error),
          invocation_seq=invocation_seq,
          usage=TokenTracker().summary(),
        )
      except asyncio.CancelledError:
        RunEventIngestor.notify_failure(execution.stream, "execution_stopped")
        raise
      finally:
        await self._finish(execution)

    return await self._launch(
      thread_id=thread_id,
      run_id=run_id,
      initial_events=initial_events,
      perform_execution=settle_failure,
    )

  async def _launch(
    self,
    *,
    thread_id: str,
    run_id: str,
    initial_events: tuple[CommittedEvent, ...],
    perform_execution: Callable[[RunExecution, int | None], Coroutine[Any, Any, None]],
    is_resume: bool = False,
  ) -> RunExecution:
    execution = RunExecution(
      run_id=run_id,
      thread_id=thread_id,
      replay_start_seq=min((e["seq"] for e in initial_events), default=0),
    )
    invocation_seq = next(
      (e["seq"] for e in reversed(initial_events) if e["event_type"] == "run_running"),
      None,
    )
    try:
      self._registry.install(execution)
      coroutine = perform_execution(execution, invocation_seq)
      try:
        task = asyncio.create_task(coroutine, name=f"run:{run_id}")
      except BaseException:
        coroutine.close()
        raise
      execution.retain(task)
      task.add_done_callback(partial(self._on_done, execution))
    except BaseException as error:
      if not isinstance(error, Exception):
        await self._finish(execution)
        raise
      attempted = asyncio.Event()
      failed_outcome = ExecutionOutcome(ExecutionReason.FAILED, error=error)

      async def settle_start_failure() -> None:
        try:
          await self._settle_outcome(
            execution,
            failed_outcome,
            error_code="resume_start_failed" if is_resume else None,
            invocation_seq=invocation_seq,
            attempted=attempted,
          )
        finally:
          try:
            await self._finish(execution)
          finally:
            attempted.set()

      coroutine = settle_start_failure()
      try:
        task = asyncio.create_task(coroutine, name=f"settle:{run_id}")
      except BaseException:
        coroutine.close()
        await self._finish(execution)
        raise
      execution.retain(task)
      self._settlements.add(task)
      task.add_done_callback(self._settlements.discard)
      task.add_done_callback(partial(self._on_done, execution))
      # 首次提交后交付启动错误；存储回滚时由后台所有者重试，接收操作不悬挂。
      await attempted.wait()
      if task.done():
        await task
      raise
    return execution

  async def _execute(
    self,
    execution: RunExecution,
    agent: Any,
    message: HumanMessage | Command,
    checkpoint: dict | None,
    initial_events: tuple[CommittedEvent, ...],
    invocation_seq: int | None,
  ) -> None:
    tracker = TokenTracker()
    identity = {"thread_id": execution.thread_id, "run_id": execution.run_id}
    try:
      RunEventIngestor.publish(execution.stream, initial_events)
      outcome = await execute_agent_loop(
        agent,
        message,
        execution=execution,
        checkpoint=checkpoint,
        token_tracker=tracker,
        append_event=(
          partial(self._ingestor.append_event, **identity)
          if self._ingestor is not None
          else None
        ),
        ingest_delta=(
          partial(self._ingestor.ingest_delta, **identity)
          if self._ingestor is not None
          else None
        ),
        ingest_message=(
          partial(self._ingestor.ingest_message, **identity)
          if self._ingestor is not None
          else None
        ),
      )
      await self._settle_outcome(
        execution, outcome, usage=tracker.summary(), invocation_seq=invocation_seq
      )
    except asyncio.CancelledError:
      # 强制取消 Task 时尚未完成持久收尾，不能发布已取消的成功事实。
      RunEventIngestor.notify_failure(execution.stream, "execution_stopped")
      raise
    finally:
      await self._finish(execution)

  async def _settle_outcome(
    self,
    execution: RunExecution,
    outcome: ExecutionOutcome,
    *,
    invocation_seq: int | None,
    usage: UsageData | None = None,
    error_code: str | None = None,
    attempted: asyncio.Event | None = None,
  ) -> None:
    # 失败结算回滚后，由原任务持有 outcome 和缓冲，仅重试事务，不重跑 Graph。
    # 等待期间释放协调锁；取消与应用关闭共用 abort_event 唤醒结算。
    execution_failed = outcome.reason is ExecutionReason.FAILED
    delay = 1
    while True:
      async with self._lock(execution):
        settlement_outcome = outcome
        settlement_error_code = error_code
        # 取消只能结束尚未失败的执行，不能覆盖已经取得的异常。
        if execution.abort_event.is_set() and not execution_failed:
          settlement_outcome = ExecutionOutcome(ExecutionReason.ABORTED)
          settlement_error_code = None
        target_status = {
          ExecutionReason.COMPLETED: RunStatus.COMPLETED,
          ExecutionReason.ABORTED: RunStatus.CANCELLED,
          ExecutionReason.FAILED: RunStatus.ERROR,
          ExecutionReason.INTERRUPTED: RunStatus.INTERRUPTED,
        }[settlement_outcome.reason]
        checkpoint_error = None
        run_snapshot = (
          await self._store.get_run(execution.run_id, execution.thread_id)
          if self._store is not None
          else None
        )
        if target_status is not RunStatus.INTERRUPTED and (
          run_snapshot is None or not RunStatus(run_snapshot["status"]).terminal
        ):
          try:
            await finish_checkpoint(
              self._checkpointer,
              thread_id=execution.thread_id,
              run_id=execution.run_id,
              status=target_status,
            )
          except Exception as error:
            checkpoint_error = error
            logger.exception(
              "checkpoint_finalization_failed run_id=%s", execution.run_id
            )
        try:
          settlement = await self._settlement.settle_execution(
            thread_id=execution.thread_id,
            run_id=execution.run_id,
            outcome=settlement_outcome,
            usage=usage,
            error_code=settlement_error_code,
            invocation_seq=invocation_seq,
          )
        except Exception as error:
          RunEventIngestor.notify_failure(execution.stream, "run_persistence_failed")
          if execution.abort_event.is_set():
            execution.cancellation_error = error
            execution.cancellation_attempt_event.set()
          if not execution_failed and not execution.abort_event.is_set():
            raise
          logger.exception(
            "Failed Run settlement will retry without executing Graph: %s/%s",
            execution.thread_id,
            execution.run_id,
          )
          if attempted is not None:
            attempted.set()
        else:
          if settlement.status.terminal and settlement.changed:
            await self._validate_settlement(execution, checkpoint_error)
          if settlement.usage is not None:
            execution.stream.publish("usage", settlement.usage)
          RunEventIngestor.publish(
            execution.stream, settlement.events, settlement=settlement
          )
          if execution.abort_event.is_set():
            execution.cancellation_error = None
            execution.cancellation_attempt_event.set()
          return
      if execution.abort_event.is_set():
        await asyncio.sleep(delay)
      else:
        try:
          await asyncio.wait_for(execution.abort_event.wait(), delay)
        except TimeoutError:
          pass
      delay = min(delay * 2, 10)

  async def _validate_settlement(
    self, execution: RunExecution, checkpoint_error: Exception | None = None
  ) -> None:
    failure_code = "run_checkpoint_inconsistent"
    try:
      if self._store is not None:
        failure_code = "run_event_inconsistent"
        await validate_run_event_consistency(
          self._store,
          thread_id=execution.thread_id,
          run_id=execution.run_id,
        )
        failure_code = "run_checkpoint_inconsistent"
        await validate_run_checkpoint_consistency(
          self._store,
          self._checkpointer,
          thread_id=execution.thread_id,
          run_id=execution.run_id,
        )
      if checkpoint_error is not None:
        raise RecoveryUnavailable(
          "checkpoint 收尾未完成，Run 的提交已保留"
        ) from checkpoint_error
    except Exception as error:
      if execution.abort_event.is_set():
        execution.cancellation_error = error
        execution.cancellation_attempt_event.set()
      logger.exception("%s run_id=%s", failure_code, execution.run_id)
      RunEventIngestor.notify_failure(execution.stream, failure_code)
      raise

  async def cancel(self, thread_id: str, run_id: str) -> RunSnapshot:
    """等待 Graph 退出；业务与 checkpoint 分别保存，结束后只读核对。"""
    execution = self._registry.get(thread_id, run_id)
    if (
      execution is not None and execution.task is not None and not execution.task.done()
    ):
      async with self._lock(execution):
        execution.request_cancel()
      attempt = asyncio.create_task(execution.cancellation_attempt_event.wait())
      try:
        await asyncio.wait(
          (execution.task, attempt), return_when=asyncio.FIRST_COMPLETED
        )
        if execution.cancellation_error is not None:
          raise RecoveryUnavailable(
            "取消收尾暂时无法提交，请稍后读取核实或重试"
          ) from execution.cancellation_error
      finally:
        attempt.cancel()
        await asyncio.gather(attempt, return_exceptions=True)
      await self.drain(execution)
    async with self._lock(execution) if execution is not None else nullcontext():
      checkpoint_error = None
      run = await self._store.get_run(run_id, thread_id) if self._store else None
      if (
        self._store is not None
        and run is not None
        and not RunStatus(run["status"]).terminal
      ):
        try:
          await finish_checkpoint(
            self._checkpointer,
            thread_id=thread_id,
            run_id=run_id,
            status="cancelled",
          )
        except Exception as error:
          checkpoint_error = error
          logger.exception("checkpoint_finalization_failed run_id=%s", run_id)
      result = await self._settlement.cancel_run(thread_id=thread_id, run_id=run_id)
      if (
        self._store is not None
        and run is not None
        and not RunStatus(run["status"]).terminal
      ):
        await validate_run_event_consistency(
          self._store, thread_id=thread_id, run_id=run_id
        )
        await validate_run_checkpoint_consistency(
          self._store, self._checkpointer, thread_id=thread_id, run_id=run_id
        )
        if checkpoint_error is not None:
          raise RecoveryUnavailable(
            "checkpoint 收尾未完成，Run 的提交已保留"
          ) from checkpoint_error
      if execution is not None and result.run["status"] == "cancelled":
        if result.events:
          RunEventIngestor.publish(
            execution.stream,
            result.events,
            settlement=CommittedRunState(RunStatus.CANCELLED, events=result.events),
          )
        execution.request_cancel()
      return result.run

  async def wait(self, execution: RunExecution) -> None:
    """等待执行及收尾；等待者取消不传播到执行，执行自身取消显式报错。"""
    task = execution.task
    if task is None:
      raise ValueError("Execution has not been started")
    try:
      await asyncio.shield(task)
    except asyncio.CancelledError:
      if not task.cancelled():
        raise
      await self._finish(execution)
      raise ExecutionStopped(
        "Local execution stopped without a committed result"
      ) from None

  async def drain(self, execution: RunExecution) -> None:
    """持久终态已释放槽位时，等待旧 Graph 退出；旧执行错误不阻塞新 Run。"""
    if execution.task is not None:
      await asyncio.shield(asyncio.gather(execution.task, return_exceptions=True))
    await self._finish(execution)

  async def _finish(self, execution: RunExecution) -> None:
    async with self._lock(execution):
      execution.stream.close()
      self._registry.remove(execution)
      if self._ingestor is not None:
        self._ingestor.release(execution)

  def _on_done(self, execution: RunExecution, task: asyncio.Task[None]) -> None:
    # Task 可能在第一次运行前取消，或 finally 被再次取消；同一关闭协议兜底。
    if self._registry.get(execution.thread_id, execution.run_id) is execution:
      cleanup = asyncio.create_task(self._finish(execution))
      self._cleanups.add(cleanup)
      cleanup.add_done_callback(self._cleanups.discard)
    if not task.cancelled() and (error := task.exception()) is not None:
      logger.error(
        "Product execution failed: thread_id=%s run_id=%s",
        execution.thread_id,
        execution.run_id,
        exc_info=(type(error), error, error.__traceback__),
      )

  async def shutdown(self) -> None:
    """关闭时请求取消；保留已有执行错误，等待结算收尾后释放资源。"""
    executions = self._registry.stop_accepting()
    for execution in executions:
      async with self._lock(execution):
        execution.request_cancel()
    cancellations = await asyncio.gather(
      *(self.cancel(e.thread_id, e.run_id) for e in executions), return_exceptions=True
    )
    for execution, cancellation in zip(executions, cancellations, strict=True):
      if isinstance(cancellation, BaseException):
        logger.error(
          "Run cancellation during shutdown failed: %s/%s",
          execution.thread_id,
          execution.run_id,
          exc_info=(type(cancellation), cancellation, cancellation.__traceback__),
        )
    # 收尾不可写时结束重试所有者；保留原持久状态和错误，不能伪造取消成功。
    tasks = {e.task for e in executions if e.task is not None} | self._settlements
    for task in tasks:
      if not task.done():
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.gather(*(self._finish(e) for e in executions))
    await asyncio.gather(*tuple(self._cleanups))
