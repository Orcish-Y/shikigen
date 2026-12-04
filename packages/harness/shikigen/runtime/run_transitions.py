"""持久 Run 的状态转换和事务提交。"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from langchain_core.messages import HumanMessage

from shikigen.contracts.events import (
  ApprovalInvalidated,
  ApprovalRequired,
  ApprovalResolved,
  ApprovalSubmission,
  Usage,
)
from shikigen.contracts.messages import message_identity
from shikigen.contracts.runs import (
  AcceptedApproval,
  ApprovalConflict,
  CommittedRunState,
  InvalidRunState,
  MessageConflict,
  RunNotFound,
  RunSnapshot,
  RunStatus,
  RunWriteResult,
  ThreadBusy,
  ThreadNotFound,
)
from shikigen.contracts.stream import UsageData
from shikigen.core.approval import validate_responses
from shikigen.core.execution import (
  ExecutionOutcome,
  ExecutionReason,
)
from shikigen.persistence import ChatStore
from shikigen.persistence.chat_store import RunTransaction
from shikigen.runtime.run_events import RunEventIngestor, RunMessageBuffer


class RunTransitions:
  """持久 Run 的状态变更；检查、状态与事件在同一事务内完成。

  不启动 Graph 或停止本地任务。独立入口返回已提交结果；事务内入口由
  调用方提交后发布。结算和取消在消息锁内提交正文、状态与事实；
  消息使用 EventStore 的统一写入入口。
  """

  def __init__(
    self, store: ChatStore, *, message_ingestor: RunEventIngestor | None = None
  ) -> None:
    self._store = store
    self._message_ingestor = message_ingestor

  @asynccontextmanager
  async def _freeze_messages(
    self, thread_id: str, run_id: str
  ) -> AsyncIterator[RunMessageBuffer | None]:
    if self._message_ingestor is None:
      yield None
      return
    async with self._message_ingestor.freeze_messages(
      thread_id=thread_id, run_id=run_id
    ) as message_buffer:
      yield message_buffer

  @staticmethod
  def _validate_message_buffer(
    message_buffer: RunMessageBuffer | None, *, thread_id: str, run_id: str
  ) -> None:
    if message_buffer is not None and (
      message_buffer.thread_id != thread_id or message_buffer.run_id != run_id
    ):
      raise InvalidRunState("Message buffer belongs to another Run")

  async def create_run(
    self,
    *,
    run_id: str,
    thread_id: str,
    entry_message: HumanMessage,
  ) -> RunWriteResult:
    """在一个写事务中检查排他并提交 Run、running 事实和入口消息。

    BEGIN IMMEDIATE 使本接口在多个连接间也串行检查。
    新库有 schema 排他约束；数据库必须使用当前 schema。
    """
    message_identity(
      {
        "type": "human",
        "content": entry_message.content,
        "message_id": entry_message.id,
      }
    )
    async with self._store.transaction() as tx:
      if not await tx.runs.thread_exists(thread_id):
        raise ThreadNotFound("Thread not found")
      if await tx.runs.has_active_run(thread_id):
        raise ThreadBusy("Thread is busy with another run")
      if await tx.events.message_by_key(thread_id, f"human:{entry_message.id}"):
        raise MessageConflict("Entry message already belongs to a run")
      await tx.runs.insert_run(run_id, thread_id, RunStatus.RUNNING)
      await RunEventIngestor.write_in_transaction(
        tx,
        thread_id,
        run_id,
        "run_running",
        "lifecycle",
        f"running:{run_id}",
        {"status": "running"},
      )
      await tx.events.write_message_in_transaction(
        thread_id=thread_id,
        run_id=run_id,
        message={
          "type": "human",
          "content": entry_message.content,
          "message_id": entry_message.id,
        },
      )
      await tx.runs.touch_thread(thread_id)
      run = await tx.runs.read_run(run_id, thread_id)
      assert run is not None
      events = await tx.events.read_events(thread_id, run_id)
      return RunWriteResult(run, tuple(events))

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
    """独立结算入口；事务成功退出后返回已提交的状态与事实。"""
    async with self._freeze_messages(thread_id, run_id) as message_buffer:
      async with self._store.transaction() as transaction:
        settlement = await self.settle_execution_in_transaction(
          transaction,
          thread_id=thread_id,
          run_id=run_id,
          outcome=outcome,
          error_code=error_code,
          invocation_seq=invocation_seq,
          usage=usage,
          message_buffer=message_buffer,
        )
      if message_buffer is not None and settlement.status.terminal:
        message_buffer.seal_after_commit()
      return settlement

  async def settle_execution_in_transaction(
    self,
    transaction: RunTransaction,
    *,
    thread_id: str,
    run_id: str,
    outcome: ExecutionOutcome,
    error_code: str | None = None,
    invocation_seq: int | None = None,
    usage: UsageData | None = None,
    message_buffer: RunMessageBuffer | None = None,
  ) -> CommittedRunState:
    """事务内校验后保存正文与状态；缓冲必须已锁定，由调用方提交并封口。"""
    self._validate_message_buffer(message_buffer, thread_id=thread_id, run_id=run_id)
    target = {
      ExecutionReason.COMPLETED: RunStatus.COMPLETED,
      ExecutionReason.ABORTED: RunStatus.CANCELLED,
      ExecutionReason.FAILED: RunStatus.ERROR,
      ExecutionReason.INTERRUPTED: RunStatus.INTERRUPTED,
    }[outcome.reason]
    if error_code is not None and (
      outcome.reason is not ExecutionReason.FAILED or not error_code.strip()
    ):
      raise ValueError("Only failed execution accepts a nonempty error code")
    if outcome.reason is ExecutionReason.FAILED:
      error_code = error_code or "execution_failed"
    error = str(outcome.error) if outcome.error is not None else None
    approval = None
    if outcome.pause is not None:
      approval = ApprovalRequired.model_validate(
        {
          "checkpoint": outcome.pause.checkpoint,
          "interrupts": list(outcome.pause.interrupts),
          "graph_signature": outcome.pause.graph_signature,
        }
      )
      if approval.checkpoint.configurable.thread_id != thread_id:
        raise ValueError("Approval checkpoint belongs to another Thread")
    run_snapshot = await transaction.runs.read_run(run_id, thread_id)
    if run_snapshot is None:
      raise RunNotFound("Run not found")
    history = await transaction.events.read_events(thread_id, run_id)
    running_event = next(
      e for e in reversed(history) if e["event_type"] == "run_running"
    )
    if invocation_seq is not None and invocation_seq != running_event["seq"]:
      raise InvalidRunState("A stale invocation cannot settle the current execution")
    if usage is not None:
      validated = Usage.model_validate(usage).model_dump(mode="json")
      previous = await transaction.runs.read_invocation_usage(
        thread_id, run_id, running_event["seq"]
      )
      if previous is not None and previous != validated:
        raise InvalidRunState("Invocation usage conflicts with its settled usage")
      if previous is None:
        await transaction.runs.insert_usage(
          thread_id, run_id, running_event["seq"], validated
        )
    total_usage, _ = await transaction.runs.read_usage(run_id, thread_id)
    settlement_key = f"settled:{run_id}:{running_event['seq']}"
    if run_snapshot["status"] != RunStatus.RUNNING:
      event = None
      if run_snapshot["status"] == RunStatus.CANCELLED:
        event = await transaction.events.event_by_key(
          thread_id, run_id, f"cancelled:{run_id}"
        )
      if event is None:
        event = await transaction.events.event_by_key(thread_id, run_id, settlement_key)
      if event is None or event["content"].get("status") != run_snapshot["status"]:
        raise InvalidRunState("Run is missing its matching settlement fact")
      events = [event]
      if run_snapshot["status"] == RunStatus.CANCELLED:
        events = [
          e for e in history if e["event_type"] == "approval_invalidated"
        ] + events
      if run_snapshot["status"] == RunStatus.INTERRUPTED:
        events = [
          e
          for e in history
          if e["event_type"] == "approval_required" and e["seq"] > running_event["seq"]
        ] + events
        if len(events) != 2:
          raise InvalidRunState("Paused Run is missing its approval fact")
      settlement = CommittedRunState(
        RunStatus(run_snapshot["status"]),
        run_snapshot["error"],
        run_snapshot["error_code"],
        tuple(events),
        changed=False,
        usage=total_usage,
      )
      return settlement
    message_events = (
      await message_buffer.write_in_transaction(
        transaction,
        generation_status="error" if target is RunStatus.ERROR else "cancelled",
      )
      if message_buffer is not None and target in (RunStatus.ERROR, RunStatus.CANCELLED)
      else ()
    )
    events = list(message_events)
    if target.terminal:
      events.extend(
        await RunEventIngestor.finish_messages(
          transaction.events, thread_id=thread_id, run_id=run_id, status=target
        )
      )
    changed = await transaction.runs.update_state(
      run_id,
      thread_id,
      status=target,
      error=error,
      error_code=error_code,
      terminal=target.terminal,
      expected_status=RunStatus.RUNNING,
    )
    if not changed:
      raise InvalidRunState("Run state changed during settlement")
    content: dict[str, Any] = {"status": target}
    if target is RunStatus.ERROR:
      content["message"] = error
      content["error_code"] = error_code
    if approval is not None:
      key = f"approval:required:{approval.checkpoint.configurable.checkpoint_id}"
      await RunEventIngestor.write_in_transaction(
        transaction,
        thread_id,
        run_id,
        "approval_required",
        "approval",
        key,
        approval.model_dump(mode="json"),
      )
      required = await transaction.events.event_by_key(thread_id, run_id, key)
      assert required is not None
      events.append(required)
    await RunEventIngestor.write_in_transaction(
      transaction,
      thread_id,
      run_id,
      f"run_{target}",
      "lifecycle",
      settlement_key,
      content,
    )
    await transaction.runs.touch_thread(thread_id)
    event = await transaction.events.event_by_key(thread_id, run_id, settlement_key)
    assert event is not None
    return CommittedRunState(
      target, error, error_code, (*events, event), usage=total_usage
    )

  async def fail_recovery(
    self,
    expected: RunSnapshot,
    error_code: str,
    message: str,
    *,
    approval: ApprovalRequired | None = None,
  ) -> RunSnapshot:
    """恢复失败与错误事实共同提交；检查扫描后的状态没有被其他操作改变。"""
    thread_id, run_id = expected["thread_id"], expected["id"]
    async with self._store.transaction() as tx:
      run = await tx.runs.read_run(run_id, thread_id)
      if run is None:
        raise RunNotFound("Run not found")
      if run != expected or RunStatus(run["status"]).terminal:
        return run
      await RunEventIngestor.finish_messages(
        tx.events, thread_id=thread_id, run_id=run_id, status="error"
      )
      if approval is not None:
        invalidated = ApprovalInvalidated(
          checkpoint=approval.checkpoint,
          interrupt_ids=[pending.id for pending in approval.interrupts],
          reason=(
            "configuration_changed"
            if error_code == "configuration_incompatible"
            else "checkpoint_corrupt"
          ),
        )
        await RunEventIngestor.write_in_transaction(
          tx,
          thread_id,
          run_id,
          "approval_invalidated",
          "approval",
          f"approval:invalidated:{approval.checkpoint.configurable.checkpoint_id}",
          invalidated.model_dump(mode="json"),
        )
      await RunEventIngestor.write_in_transaction(
        tx,
        thread_id,
        run_id,
        "run_error",
        "lifecycle",
        f"recovery:{run_id}:{error_code}",
        {"status": "error", "message": message, "error_code": error_code},
      )
      await tx.runs.update_state(
        run_id,
        thread_id,
        status=RunStatus.ERROR,
        terminal=True,
        error=message,
        error_code=error_code,
        expected_status=run["status"],
      )
      await tx.runs.touch_thread(thread_id)
      updated = await tx.runs.read_run(run_id, thread_id)
      assert updated is not None
      return updated

  async def cancel_run(self, *, thread_id: str, run_id: str) -> RunWriteResult:
    """独立取消入口；事务成功退出后返回实际已提交的状态与事实。"""
    async with self._freeze_messages(thread_id, run_id) as message_buffer:
      async with self._store.transaction() as transaction:
        cancellation = await self.cancel_run_in_transaction(
          transaction,
          thread_id=thread_id,
          run_id=run_id,
          message_buffer=message_buffer,
        )
      if message_buffer is not None and RunStatus(cancellation.run["status"]).terminal:
        message_buffer.seal_after_commit()
      return cancellation

  async def cancel_run_in_transaction(
    self,
    transaction: RunTransaction,
    *,
    thread_id: str,
    run_id: str,
    message_buffer: RunMessageBuffer | None = None,
  ) -> RunWriteResult:
    """事务内校验后保存中止正文与取消事实；调用方提交并封口。"""
    self._validate_message_buffer(message_buffer, thread_id=thread_id, run_id=run_id)
    run = await transaction.runs.read_run(run_id, thread_id)
    if run is None:
      raise RunNotFound("Run not found")
    if RunStatus(run["status"]).terminal:
      return RunWriteResult(run, ())
    buffered_events = (
      await message_buffer.write_in_transaction(
        transaction, generation_status="cancelled"
      )
      if message_buffer is not None
      else ()
    )
    message_events = (
      *buffered_events,
      *await RunEventIngestor.finish_messages(
        transaction.events, thread_id=thread_id, run_id=run_id, status="cancelled"
      ),
    )
    history = await transaction.events.read_events(thread_id, run_id)
    keys = []
    if run["status"] == "interrupted":
      pending = next(
        (e for e in reversed(history) if e["category"] == "approval"), None
      )
      if pending is None or pending["event_type"] != "approval_required":
        raise InvalidRunState("Paused Run is missing its pending approval")
      required = ApprovalRequired.model_validate(pending["content"])
      invalidated = ApprovalInvalidated(
        checkpoint=required.checkpoint,
        interrupt_ids=[item.id for item in required.interrupts],
      )
      key = f"approval:invalidated:{required.checkpoint.configurable.checkpoint_id}"
      await RunEventIngestor.write_in_transaction(
        transaction,
        thread_id,
        run_id,
        "approval_invalidated",
        "approval",
        key,
        invalidated.model_dump(mode="json"),
      )
      keys.append(key)
    key = f"cancelled:{run_id}"
    await RunEventIngestor.write_in_transaction(
      transaction,
      thread_id,
      run_id,
      "run_cancelled",
      "lifecycle",
      key,
      {"status": "cancelled"},
    )
    keys.append(key)
    await transaction.runs.update_state(
      run_id,
      thread_id,
      status=RunStatus.CANCELLED,
      terminal=True,
    )
    await transaction.runs.touch_thread(thread_id)
    updated = await transaction.runs.read_run(run_id, thread_id)
    assert updated is not None
    events = list(message_events)
    for key in keys:
      event = await transaction.events.event_by_key(thread_id, run_id, key)
      assert event is not None
      events.append(event)
    return RunWriteResult(updated, tuple(events))

  async def accept_approval_decisions(
    self,
    *,
    thread_id: str,
    run_id: str,
    submission: ApprovalSubmission,
  ) -> AcceptedApproval:
    """串行检查当前暂停，原子保存响应与 running；不调用 Graph。"""
    async with self._store.transaction() as tx:
      run = await tx.runs.read_run(run_id, thread_id)
      if run is None:
        raise RunNotFound("Run not found")
      if run["status"] != RunStatus.INTERRUPTED:
        raise ApprovalConflict("Run is not waiting for approval; read current facts")
      history = await tx.events.read_events(thread_id, run_id)
      last_approval = next(
        (e for e in reversed(history) if e["category"] == "approval"), None
      )
      if last_approval is None or last_approval["event_type"] != "approval_required":
        raise InvalidRunState("Paused Run is missing its pending approval")
      required = ApprovalRequired.model_validate(last_approval["content"])
      if required.checkpoint.configurable.thread_id != thread_id:
        raise InvalidRunState("Approval belongs to another Thread")
      resume = validate_responses(required, submission)
      resolved = ApprovalResolved(
        checkpoint=required.checkpoint, responses=submission.responses
      )
      checkpoint_id = required.checkpoint.configurable.checkpoint_id
      resolved_key = f"approval:resolved:{checkpoint_id}"
      running_key = f"running:{run_id}:{checkpoint_id}"
      await RunEventIngestor.write_in_transaction(
        tx,
        thread_id,
        run_id,
        "approval_resolved",
        "approval",
        resolved_key,
        resolved.model_dump(mode="json", exclude_none=True),
      )
      await RunEventIngestor.write_in_transaction(
        tx,
        thread_id,
        run_id,
        "run_running",
        "lifecycle",
        running_key,
        {"status": "running"},
      )
      await tx.runs.update_state(
        run_id,
        thread_id,
        status=RunStatus.RUNNING,
        terminal=False,
      )
      await tx.runs.touch_thread(thread_id)
      resolved_event = await tx.events.event_by_key(thread_id, run_id, resolved_key)
      running_event = await tx.events.event_by_key(thread_id, run_id, running_key)
      assert resolved_event is not None and running_event is not None
      return AcceptedApproval(
        required.checkpoint.model_dump(mode="json"),
        resume,
        (resolved_event, running_event),
      )
