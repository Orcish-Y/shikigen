"""业务事件校验独立于 checkpoint；各收尾入口保留拒绝不一致记录的行为。"""

import tempfile
import unittest
import uuid
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import httpx
from agent_fixtures import make_builtin_agent_library
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.base import CheckpointMetadata, empty_checkpoint
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from runtime_fixtures import assemble_test_runtime
from shikigen.app_config import AppConfig, McpConfig, ModelConfig
from shikigen.contracts.runs import RunNotFound, RunStatus
from shikigen.core.execution import ExecutionOutcome, ExecutionReason
from shikigen.persistence import ChatStore
from shikigen.runtime.run_checkpoint_consistency import (
  validate_run_checkpoint_consistency,
)
from shikigen.runtime.run_event_consistency import (
  RunEventMismatch,
  validate_run_event_consistency,
)
from shikigen.runtime.run_execution import RunExecutionCoordinator

from app.server import app


class RunEventConsistencyTests(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.store = await ChatStore.open(Path(directory.name) / "chat.db")
    self.addAsyncCleanup(self.store.close)
    self.checkpointer = InMemorySaver()

    def answer(state: MessagesState):
      return {"messages": [AIMessage(id="answer", content="done")]}

    # Harness 要求根 Graph values 为映射；此处桥接 ty 的 TypedDictLike 约束。
    graph = StateGraph(cast(Any, MessagesState))
    graph.add_node("answer", answer)
    graph.add_edge(START, "answer")
    graph.add_edge("answer", END)
    self.runtime = assemble_test_runtime(
      config=AppConfig(
        agent_library=make_builtin_agent_library(), model=ModelConfig(), mcp=McpConfig()
      ),
      agent=graph.compile(checkpointer=self.checkpointer),
      chat_store=self.store,
    )
    self.addAsyncCleanup(self.runtime.lifecycle.shutdown)
    self.transitions = self.runtime.runs._transitions

  async def seed_run(self, status: RunStatus = RunStatus.CANCELLED):
    thread_id, run_id = uuid.uuid4().hex, uuid.uuid4().hex
    await self.store.create_thread(thread_id)
    await self.transitions.create_run(
      thread_id=thread_id,
      run_id=run_id,
      entry_message=HumanMessage(id=uuid.uuid4().hex, content="start"),
    )
    if status.terminal:
      await self.transitions.settle_execution(
        thread_id=thread_id,
        run_id=run_id,
        outcome=ExecutionOutcome(
          {
            RunStatus.COMPLETED: ExecutionReason.COMPLETED,
            RunStatus.CANCELLED: ExecutionReason.ABORTED,
            RunStatus.ERROR: ExecutionReason.FAILED,
          }[status],
          error=RuntimeError("fixture failure") if status is RunStatus.ERROR else None,
        ),
      )
    elif status is RunStatus.INTERRUPTED:
      async with self.store.transaction() as transaction:
        await transaction.runs.update_state(
          run_id, thread_id, status=status, terminal=False
        )
    return thread_id, run_id

  async def append_approval(self, thread_id: str, run_id: str, event_type: str):
    async with self.store.transaction() as transaction:
      await transaction.events.insert_fact(
        thread_id, run_id, event_type, "approval", uuid.uuid4().hex, {}
      )

  async def corrupt_terminal_event(self, thread_id: str, run_id: str):
    async with self.store.transaction():
      await self.store._connection.execute(
        "UPDATE run_events SET content_json = '{}' "
        "WHERE thread_id = ? AND run_id = ? AND category = 'lifecycle' "
        "AND event_type != 'run_running'",
        (thread_id, run_id),
      )

  async def test_unknown_run_is_reported(self):
    with self.assertRaises(RunNotFound):
      await validate_run_event_consistency(
        self.store, thread_id="missing", run_id="missing"
      )

  async def test_running_and_interrupted_runs_can_still_have_pending_approval(self):
    for status in (RunStatus.RUNNING, RunStatus.INTERRUPTED):
      with self.subTest(status=status):
        thread_id, run_id = await self.seed_run(status)
        await self.append_approval(thread_id, run_id, "approval_required")
        await validate_run_event_consistency(
          self.store, thread_id=thread_id, run_id=run_id
        )

  async def test_terminal_statuses_accept_the_latest_resolved_or_invalidated_approval(
    self,
  ):
    for status in (RunStatus.COMPLETED, RunStatus.ERROR, RunStatus.CANCELLED):
      for approval_type in ("approval_resolved", "approval_invalidated"):
        with self.subTest(status=status, approval_type=approval_type):
          thread_id, run_id = await self.seed_run(status)
          await self.append_approval(thread_id, run_id, "approval_required")
          await self.append_approval(thread_id, run_id, approval_type)
          await validate_run_event_consistency(
            self.store, thread_id=thread_id, run_id=run_id
          )

  async def test_missing_or_inconsistent_latest_lifecycle_is_rejected(self):
    for fault in ("missing", "missing_status", "wrong_latest_status"):
      with self.subTest(fault=fault):
        thread_id, run_id = await self.seed_run()
        if fault == "missing_status":
          await self.corrupt_terminal_event(thread_id, run_id)
        else:
          async with self.store.transaction() as transaction:
            if fault == "missing":
              await self.store._connection.execute(
                "DELETE FROM run_events WHERE thread_id = ? AND run_id = ? "
                "AND category = 'lifecycle'",
                (thread_id, run_id),
              )
            else:
              await transaction.events.insert_fact(
                thread_id,
                run_id,
                "run_error",
                "lifecycle",
                uuid.uuid4().hex,
                {"status": "error"},
              )
        with self.assertRaisesRegex(RunEventMismatch, "终态缺少匹配事件"):
          await validate_run_event_consistency(
            self.store, thread_id=thread_id, run_id=run_id
          )

  async def test_pending_approval_is_rejected_without_modifying_committed_records(self):
    thread_id, run_id = await self.seed_run()
    await self.append_approval(thread_id, run_id, "approval_required")
    original_run = await self.store.get_run(run_id, thread_id)
    original_events = await self.store.list_run_events(thread_id, run_id)
    with self.assertRaisesRegex(RunEventMismatch, "仍存在有效审批"):
      await validate_run_event_consistency(
        self.store, thread_id=thread_id, run_id=run_id
      )
    self.assertEqual(await self.store.get_run(run_id, thread_id), original_run)
    self.assertEqual(
      await self.store.list_run_events(thread_id, run_id), original_events
    )

  async def test_checkpoint_validator_does_not_validate_business_event_consistency(
    self,
  ):
    for fault in ("lifecycle", "approval"):
      with self.subTest(fault=fault):
        thread_id, run_id = await self.seed_run()
        checkpoint = empty_checkpoint()
        checkpoint["channel_values"] = {"messages": []}
        checkpoint["channel_versions"] = {"messages": "1"}
        await self.checkpointer.aput(
          {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}},
          checkpoint,
          cast(
            CheckpointMetadata,
            {
              "source": "update",
              "step": 0,
              "run_id": run_id,
              "run_status": "cancelled",
            },
          ),
          checkpoint["channel_versions"],
        )
        if fault == "lifecycle":
          await self.corrupt_terminal_event(thread_id, run_id)
        else:
          await self.append_approval(thread_id, run_id, "approval_required")
        await validate_run_checkpoint_consistency(
          self.store, self.checkpointer, thread_id=thread_id, run_id=run_id
        )
        with self.assertRaises(RunEventMismatch):
          await validate_run_event_consistency(
            self.store, thread_id=thread_id, run_id=run_id
          )

  async def test_execution_reports_business_error_and_preserves_committed_terminal(
    self,
  ):
    thread_id = await self.runtime.threads.create_thread()
    settle_execution_fn = self.transitions.settle_execution

    async def settle_with_invalid_event(**kwargs):
      settlement = await settle_execution_fn(**kwargs)
      await self.corrupt_terminal_event(kwargs["thread_id"], kwargs["run_id"])
      return settlement

    with (
      patch.object(self.transitions, "settle_execution", new=settle_with_invalid_event),
      self.assertLogs("shikigen.runtime.run_execution", level="ERROR"),
    ):
      execution = await self.runtime.runs.start_run(thread_id, "start")
      with self.assertRaises(RunEventMismatch):
        await self.runtime.runs.wait_run(execution)
    run = await self.store.get_run(execution.run_id, thread_id)
    assert run is not None
    self.assertEqual(run["status"], "completed")
    events = [event async for event in execution.stream.subscribe()]
    self.assertEqual(
      [event.data["code"] for event in events if event.event == "stream_failed"],
      ["run_event_inconsistent"],
    )
    self.assertFalse(any(event.event == "status" for event in events))

  async def test_explicit_cancel_reports_business_error_after_commit(self):
    cancel_run_fn = self.transitions.cancel_run

    async def cancel_with_invalid_event(*, thread_id, run_id):
      result = await cancel_run_fn(thread_id=thread_id, run_id=run_id)
      await self.corrupt_terminal_event(thread_id, run_id)
      return result

    for checkpointer in (None, self.checkpointer):
      with self.subTest(has_checkpointer=checkpointer is not None):
        thread_id, run_id = await self.seed_run(RunStatus.RUNNING)
        coordinator = RunExecutionCoordinator(
          self.runtime.executions,
          self.transitions,
          store=self.store,
          checkpointer=checkpointer,
        )
        with patch.object(
          self.transitions, "cancel_run", new=cancel_with_invalid_event
        ):
          with self.assertRaises(RunEventMismatch):
            await coordinator.cancel(thread_id, run_id)
        run = await self.store.get_run(run_id, thread_id)
        assert run is not None
        self.assertEqual(run["status"], "cancelled")

  async def test_recovery_reports_business_error_and_preserves_failed_run(self):
    thread_id, run_id = await self.seed_run(RunStatus.RUNNING)
    fail_recovery_fn = self.transitions.fail_recovery

    async def fail_with_invalid_event(expected, error_code, message, **kwargs):
      run = await fail_recovery_fn(expected, error_code, message, **kwargs)
      await self.corrupt_terminal_event(run["thread_id"], run["id"])
      return run

    with (
      patch.object(self.transitions, "fail_recovery", new=fail_with_invalid_event),
      self.assertLogs("shikigen.runtime.recovery", level="ERROR"),
    ):
      with self.assertRaises(RunEventMismatch):
        await self.runtime.runs.recovery.reconcile_run(thread_id, run_id)
    run = await self.store.get_run(run_id, thread_id)
    assert run is not None
    self.assertEqual(run["status"], "error")
    self.assertEqual(run["error_code"], "invocation_lost")

  async def test_new_run_returns_conflict_when_previous_business_events_are_invalid(
    self,
  ):
    thread_id = await self.runtime.threads.create_thread()
    execution = await self.runtime.runs.start_run(thread_id, "start")
    run = await self.runtime.runs.wait_run(execution)
    self.assertEqual(run["status"], "completed")
    await self.corrupt_terminal_event(thread_id, execution.run_id)
    original_events = await self.store.list_run_events(thread_id, execution.run_id)
    with (
      patch.object(app.state, "runtime", self.runtime, create=True),
      patch.object(
        self.runtime.agents,
        "create_run_agent",
        wraps=self.runtime.agents.create_run_agent,
      ) as create_agent,
    ):
      async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
      ) as client:
        response = await client.post(
          f"/api/threads/{thread_id}/stream", json={"message": "next"}
        )
    self.assertEqual(response.status_code, 409, response.text)
    self.assertIn("终态缺少匹配事件", response.json()["detail"])
    create_agent.assert_not_awaited()
    self.assertEqual(
      await self.store.list_run_events(thread_id, execution.run_id), original_events
    )
