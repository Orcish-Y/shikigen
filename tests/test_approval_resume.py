import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from agent_fixtures import make_builtin_agent_library
from langchain.agents import create_agent
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.prebuilt import ToolRuntime
from langgraph.types import Command
from pydantic import ValidationError
from runtime_fixtures import ToolModel, assemble_test_runtime, make_tool_bindings
from shikigen.app_config import AppConfig, McpConfig, ModelConfig
from shikigen.contracts.events import ApprovalSubmission
from shikigen.contracts.runs import (
  ApprovalConfigurationConflict,
  ApprovalConflict,
  InvalidApprovalResponse,
  InvalidRunState,
)
from shikigen.core.approval import build_approval_middleware
from shikigen.core.execution import ExecutionOutcome, ExecutionReason
from shikigen.persistence import ChatStore
from shikigen.runtime.run_observation import RunObservation
from shikigen.runtime.run_transitions import RunTransitions
from sse_fixtures import parse_sse_frames
from starlette.requests import ClientDisconnect, Request
from test_approval_pause import NESTED_TOOL_BINDINGS, nested_graph

from app.routes.run import submit_approval_decisions
from app.run_contract import SSE_EVENT
from app.server import app


class ApprovalResumeTests(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.path = Path(directory.name) / "product.db"
    self.store = await ChatStore.open(self.path)
    self.addAsyncCleanup(self.store.close)
    self.calls = []

    @tool
    def write_file(path: str) -> str:
      """Write a file."""
      self.calls.append(path)
      return "written"

    @tool
    def bash(command: str) -> str:
      """Run a command."""
      self.calls.append(command)
      return "done"

    self.tool_bindings = make_tool_bindings([write_file, bash])
    self.agent = create_agent(
      ToolModel(
        responses=[
          AIMessage(
            id="ai-1",
            content="",
            tool_calls=[
              {"id": "write-1", "name": "write_file", "args": {"path": "a.txt"}},
              {"id": "bash-1", "name": "bash", "args": {"command": "first"}},
              {"id": "bash-repeat", "name": "bash", "args": {"command": "first-again"}},
            ],
          ),
          AIMessage(
            id="ai-2",
            content="",
            tool_calls=[
              {"id": "bash-2", "name": "bash", "args": {"command": "second"}},
            ],
          ),
          AIMessage(id="ai-3", content="done"),
        ]
      ),
      tools=[write_file, bash],
      middleware=[
        build_approval_middleware(
          ["write_file", "bash"], tool_bindings=self.tool_bindings
        )
      ],
      checkpointer=InMemorySaver(),
    )
    self.runtime = self.make_runtime(self.agent, self.store)
    self.thread = await self.runtime.threads.create_thread()
    self.first = await self.runtime.runs.start_run(self.thread, "do work")
    self.run_id = self.first.run_id
    self.assertEqual(
      (await self.runtime.runs.wait_run(self.first))["status"], "interrupted"
    )

  def make_runtime(self, agent, store, *, tool_bindings=None):
    runtime = assemble_test_runtime(
      config=AppConfig(
        agent_library=make_builtin_agent_library(), model=ModelConfig(), mcp=McpConfig()
      ),
      agent=agent,
      chat_store=store,
      tool_bindings=self.tool_bindings if tool_bindings is None else tool_bindings,
    )
    self.addAsyncCleanup(runtime.lifecycle.shutdown)
    return runtime

  async def facts(self):
    return await self.store.list_run_events(self.thread, self.run_id)

  async def responses(self):
    required = next(
      e for e in reversed(await self.facts()) if e["event_type"] == "approval_required"
    )
    return {
      item["id"]: {
        "decisions": [{"type": "approve"} for _ in item["value"]["action_requests"]]
      }
      for item in required["content"]["interrupts"]
    }

  async def test_two_pauses_concurrent_response_and_exact_resume(self):
    responses = await self.responses()
    first_pending = (await self.facts())[-2]["content"]
    with patch.object(
      self.agent, "astream_events", wraps=self.agent.astream_events
    ) as calls:
      results = await asyncio.gather(
        self.runtime.runs.resume_run(self.thread, self.run_id, responses),
        self.runtime.runs.resume_run(self.thread, self.run_id, responses),
        return_exceptions=True,
      )
      successes = [r for r in results if not isinstance(r, Exception)]
      self.assertEqual(len(successes), 1)
      self.assertEqual(sum(isinstance(r, ApprovalConflict) for r in results), 1)
      resumed = successes[0]
      self.assertEqual(
        (await self.runtime.runs.wait_run(resumed))["status"], "interrupted"
      )
      self.assertEqual(calls.call_count, 1)
      self.assertIsInstance(calls.call_args.args[0], Command)
      decisions = next(iter(calls.call_args.args[0].resume.values()))["decisions"]
      self.assertEqual(
        [decision["tool_call_id"] for decision in decisions],
        ["write-1", "bash-1", "bash-repeat"],
      )
      self.assertNotIn("tool_call_id", next(iter(responses.values()))["decisions"][0])
      self.assertEqual(
        calls.call_args.kwargs["config"]["configurable"],
        first_pending["checkpoint"]["configurable"],
      )
    self.assertEqual(resumed.run_id, self.run_id)
    self.assertCountEqual(self.calls, ["a.txt", "first", "first-again"])
    with self.assertRaises(ApprovalConflict):
      await self.runtime.runs.resume_run(self.thread, self.run_id, responses)
    second = await self.responses()
    self.assertTrue(set(second).isdisjoint(responses))
    # 第二轮 reject 不执行工具，但会把拒绝结果交回 Graph。
    second[next(iter(second))]["decisions"] = [
      {"type": "reject", "message": "do not run"}
    ]
    final = await self.runtime.runs.resume_run(self.thread, self.run_id, second)
    self.assertEqual((await self.runtime.runs.wait_run(final))["status"], "completed")
    self.assertCountEqual(self.calls, ["a.txt", "first", "first-again"])
    facts = await self.facts()
    self.assertEqual(
      len([e for e in facts if e["event_type"] == "approval_resolved"]), 2
    )
    self.assertEqual(len([e for e in facts if e["event_type"] == "run_running"]), 3)
    messages = [e for e in facts if e["category"] == "message"]
    self.assertEqual(len({e["event_key"] for e in messages}), len(messages))
    self.assertEqual(
      len([e for e in messages if e["event_type"] == "human_message"]), 1
    )
    live = [
      e.data async for e in final.stream.subscribe() if e.event == "durable_event"
    ]
    self.assertEqual(live, [e for e in facts if e["seq"] >= final.replay_start_seq])
    observation = await self.runtime.runs.observe_run(self.thread, self.run_id)
    self.assertEqual(
      [e.data async for e in observation if e.event == "durable_event"], facts
    )
    with self.assertRaises(InvalidRunState):
      await RunTransitions(self.store).settle_execution(
        thread_id=self.thread,
        run_id=self.run_id,
        invocation_seq=1,
        outcome=ExecutionOutcome(ExecutionReason.COMPLETED),
      )

  async def test_missing_pending_node_prevents_tool_execution(self):
    await self.check_missing_node("ToolIdentityApprovalMiddleware.after_model")

  async def test_missing_tool_node_prevents_approval(self):
    await self.check_missing_node("tools")

  async def check_missing_node(self, node_name):
    responses = await self.responses()
    graph = self.agent.get_graph()
    graph.nodes.pop(node_name)
    with (
      patch.object(self.agent, "get_graph", return_value=graph),
      self.assertRaises(ApprovalConfigurationConflict),
    ):
      await self.runtime.runs.resume_run(self.thread, self.run_id, responses)
    self.assertEqual(self.calls, [])
    run = await self.store.get_run(self.run_id, self.thread)
    assert run is not None
    self.assertEqual(run["error_code"], "configuration_incompatible")
    self.assertFalse(
      any(e["event_type"] == "approval_resolved" for e in await self.facts())
    )

  async def test_invalid_responses_leave_pending_unchanged(self):
    before = await self.facts()
    responses = await self.responses()
    identity = next(iter(responses))
    with self.assertRaises(InvalidApprovalResponse):
      await self.runtime.runs.resume_run(
        self.thread, self.run_id, {identity: {"decisions": [{"type": "approve"}]}}
      )
    for decision in (
      {"type": "edit"},
      {"type": "respond"},
      {"type": "approve", "tool_call_id": "forged"},
      {"type": "approve", "message": "extra"},
    ):
      with self.assertRaises(ValidationError):
        await self.runtime.runs.resume_run(
          self.thread, self.run_id, {identity: {"decisions": [decision, decision]}}
        )
    with self.assertRaises(ApprovalConflict):
      await self.runtime.runs.resume_run(
        self.thread, self.run_id, {"old": responses[identity]}
      )
    with patch.object(self.agent, "aget_state", side_effect=OSError("unavailable")):
      with self.assertRaises(InvalidRunState):
        await self.runtime.runs.resume_run(self.thread, self.run_id, responses)
    self.assertEqual(await self.facts(), before)
    self.assertEqual(self.calls, [])

  async def test_acceptance_rollback_and_cross_connection_competition(self):
    submission = ApprovalSubmission(responses=await self.responses())
    before = await self.facts()
    original = self.store._events.insert_fact

    async def fail(*args):
      if args[2] == "run_running":
        raise OSError("disk failed")
      await original(*args)

    with patch.object(self.store._events, "insert_fact", side_effect=fail):
      with self.assertRaises(OSError):
        await RunTransitions(self.store).accept_approval_decisions(
          thread_id=self.thread, run_id=self.run_id, submission=submission
        )
    self.assertEqual(await self.facts(), before)
    self.assertEqual(
      (await self.store.get_run(self.run_id, self.thread))["status"], "interrupted"
    )
    other = await ChatStore.open(self.path)
    self.addAsyncCleanup(other.close)
    results = await asyncio.gather(
      *[
        RunTransitions(store).accept_approval_decisions(
          thread_id=self.thread, run_id=self.run_id, submission=submission
        )
        for store in (self.store, other)
      ],
      return_exceptions=True,
    )
    self.assertEqual(sum(isinstance(r, ApprovalConflict) for r in results), 1)
    self.assertEqual(
      len([e for e in await self.facts() if e["event_type"] == "approval_resolved"]), 1
    )
    self.assertEqual(self.calls, [])  # 接受事务本身不执行 Graph。

  async def test_waits_for_previous_cleanup_and_survives_caller_cancellation(self):
    # 下一次暂停已经提交，但旧 invocation 仍在发布/清理。
    settled, release = asyncio.Event(), asyncio.Event()
    transitions = self.runtime.runs._transitions
    original = transitions.settle_execution

    async def settle(*args, **kwargs):
      result = await original(*args, **kwargs)
      settled.set()
      await release.wait()
      return result

    with patch.object(transitions, "settle_execution", side_effect=settle):
      second = await self.runtime.runs.resume_run(
        self.thread, self.run_id, await self.responses()
      )
      await asyncio.wait_for(settled.wait(), 3)
      caller = asyncio.create_task(
        self.runtime.runs.resume_run(self.thread, self.run_id, await self.responses())
      )
      await asyncio.sleep(0.02)
      self.assertFalse(caller.done())
      self.assertIs(self.runtime.executions.get(self.thread, self.run_id), second)
      caller.cancel()
      with self.assertRaises(asyncio.CancelledError):
        await caller
      release.set()
      await self.runtime.runs.wait_run(second)
      for _ in range(200):
        row = await self.runtime.runs.read_run(self.thread, self.run_id)
        if row["status"] == "completed":
          break
        await asyncio.sleep(0.01)
      self.assertEqual(row["status"], "completed")
      self.assertCountEqual(self.calls, ["a.txt", "first", "first-again", "second"])

  async def test_start_failure_preserves_resolved_fact(self):
    with patch.object(
      self.runtime.executions,
      "install",
      side_effect=RuntimeError("cannot start"),
    ):
      with self.assertRaisesRegex(RuntimeError, "cannot start"):
        await self.runtime.runs.resume_run(
          self.thread, self.run_id, await self.responses()
        )
    run = await self.runtime.runs.read_run(self.thread, self.run_id)
    self.assertEqual(run["status"], "error")
    self.assertEqual(run["error_code"], "resume_start_failed")
    self.assertEqual(
      len([e for e in await self.facts() if e["event_type"] == "approval_resolved"]), 1
    )
    self.assertEqual(self.calls, [])

  async def test_http_submission_conflicts_and_rebuild(self):
    body = {"responses": await self.responses()}
    previous = await self.facts()
    with patch.object(app.state, "runtime", self.runtime, create=True):
      async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
      ) as client:
        url = f"/api/threads/{self.thread}/runs/{self.run_id}/approval-decisions"
        wrong = await client.post(url.replace(self.thread, "wrong"), json=body)
        self.assertEqual(wrong.status_code, 404)
        invalid = await client.post(
          url, json={"responses": {"x": {"decisions": [{"type": "edit"}]}}}
        )
        self.assertEqual(invalid.status_code, 422)
        response = await client.post(url, json=body)
        self.assertEqual(response.status_code, 200)
        frames = parse_sse_frames(response.text)
        self.assertEqual(
          frames[0],
          {
            "event": "metadata",
            "data": {
              "thread_id": self.thread,
              "run_id": self.run_id,
              "status": "running",
            },
          },
        )
        observed_seqs = [f["data"]["seq"] for f in frames if f["event"] == "event"]
        self.assertEqual(
          observed_seqs, [f["seq"] for f in (await self.facts())[len(previous) :]]
        )
        for frame in frames:
          SSE_EVENT.validate_python(frame)
        self.assertTrue(
          any(
            f["event"] == "event" and f["data"]["event_type"] == "resolved"
            for f in frames
          )
        )
        again = await client.post(url, json=body)
        self.assertEqual(again.status_code, 409)
        current = await client.get(again.json()["detail"]["stream"])
        self.assertEqual(current.status_code, 200)
        self.assertIn('"event_type":"required"', current.text)

  async def test_old_execution_observation_stays_with_its_invocation_after_resume(self):
    previous = await self.facts()
    resumed = await self.runtime.runs.resume_run(
      self.thread, self.run_id, await self.responses()
    )
    await self.runtime.runs.wait_run(resumed)
    observation = RunObservation.from_execution(self.first)
    self.assertEqual(
      [e.data async for e in observation if e.event == "durable_event"], previous
    )
    observation = RunObservation.from_execution(resumed)
    self.assertEqual(
      [e.data async for e in observation if e.event == "durable_event"],
      (await self.facts())[len(previous) :],
    )

  async def test_resume_send_failure_releases_observation_and_keeps_execution(self):
    body = ApprovalSubmission(responses=await self.responses())
    with patch.object(app.state, "runtime", self.runtime, create=True):
      response = await submit_approval_decisions(
        self.thread, self.run_id, body, Request({"type": "http", "app": app})
      )
    execution = self.runtime.executions.get(self.thread, self.run_id)
    self.assertIsNotNone(execution)
    self.assertEqual(len(execution.stream._subscribers), 1)

    async def fail_send(message):
      raise OSError("disconnected before body")

    with self.assertRaises(ClientDisconnect):
      await response(
        {"type": "http", "asgi": {"spec_version": "2.4"}}, AsyncMock(), fail_send
      )
    self.assertEqual(len(execution.stream._subscribers), 0)
    self.assertFalse(execution.abort_event.is_set())
    self.assertEqual(
      (await self.runtime.runs.wait_run(execution))["status"], "interrupted"
    )

  async def test_nested_interrupts_resume_together(self):
    runtime = self.make_runtime(
      nested_graph(), self.store, tool_bindings=NESTED_TOOL_BINDINGS
    )
    thread = await runtime.threads.create_thread()
    first = await runtime.runs.start_run(thread, "nested")
    await runtime.runs.wait_run(first)
    pending = (await runtime.runs.list_run_events(thread, first.run_id))[-2]["content"][
      "interrupts"
    ]
    responses = {p["id"]: {"decisions": [{"type": "approve"}]} for p in pending}
    self.assertEqual(len(responses), 2)
    with self.assertRaises(ApprovalConflict):
      await runtime.runs.resume_run(
        thread, first.run_id, {pending[0]["id"]: responses[pending[0]["id"]]}
      )
    resumed = await runtime.runs.resume_run(thread, first.run_id, responses)
    self.assertEqual((await runtime.runs.wait_run(resumed))["status"], "completed")

  async def test_observe_active_resume_combines_history_and_current_cache_once(self):
    entered, release = asyncio.Event(), asyncio.Event()
    original = self.store.append_committed_event

    async def append(**kwargs):
      if kwargs["event_type"] == "tool_message":
        entered.set()
        await release.wait()
      return await original(**kwargs)

    with patch.object(self.store, "append_committed_event", side_effect=append):
      resumed = await self.runtime.runs.resume_run(
        self.thread, self.run_id, await self.responses()
      )
      execution_task = resumed.task
      assert execution_task is not None
      tool_message_waiter = asyncio.create_task(entered.wait())
      try:
        ready, _ = await asyncio.wait(
          {tool_message_waiter, execution_task},
          timeout=30,
          return_when=asyncio.FIRST_COMPLETED,
        )
        if execution_task in ready:
          await execution_task
        self.assertIn(tool_message_waiter, ready, "未观察到工具结果开始写入")
        observation = await self.runtime.runs.observe_run(self.thread, self.run_id)
        self.assertEqual(observation.metadata["status"], "running")
      finally:
        release.set()
        tool_message_waiter.cancel()
        await asyncio.gather(tool_message_waiter, return_exceptions=True)
      seen = [e.data async for e in observation if e.event == "durable_event"]
      await self.runtime.runs.wait_run(resumed)
    self.assertEqual(seen, await self.facts())
    self.assertEqual(len({e["seq"] for e in seen}), len(seen))

  async def test_disallowed_decision_does_not_consume_pending(self):
    from shikigen.contracts.events import ApprovalRequired
    from shikigen.core.approval import validate_responses

    required = ApprovalRequired.model_validate((await self.facts())[-2]["content"])
    # 自定义策略可只允许批准；模型字段允许 reject 不代表该动作允许拒绝。
    required.interrupts[0].value["review_configs"][0]["allowed_decisions"] = ["approve"]
    responses = await self.responses()
    responses[next(iter(responses))]["decisions"][0] = {"type": "reject"}
    with self.assertRaises(InvalidApprovalResponse):
      validate_responses(required, ApprovalSubmission(responses=responses))

  async def test_sqlite_resume_after_tool_error_replays_without_duplicate_messages(
    self,
  ):
    bash_commands = []

    @tool
    def time_failure(runtime: ToolRuntime) -> ToolMessage:
      """Return a tool failure without an artifact."""
      return ToolMessage(
        content="No time zone found with key Asia/Shanghai",
        tool_call_id=runtime.tool_call_id,
        name="time_failure",
        status="error",
      )

    @tool
    def bash(command: str) -> str:
      """Record approved commands without executing a subprocess."""
      bash_commands.append(command)
      return "Wednesday"

    async with AsyncSqliteSaver.from_conn_string(str(self.path)) as checkpointer:
      tool_bindings = make_tool_bindings([time_failure, bash])
      agent = create_agent(
        ToolModel(
          responses=[
            AIMessage(
              id="time-call",
              content="",
              tool_calls=[{"id": "time-1", "name": "time_failure", "args": {}}],
            ),
            AIMessage(
              id="bash-call",
              content="",
              tool_calls=[
                {"id": "bash-fallback", "name": "bash", "args": {"command": "date /t"}}
              ],
            ),
            AIMessage(id="weekday", content="Wednesday"),
          ]
        ),
        tools=[time_failure, bash],
        middleware=[
          build_approval_middleware(["write_file", "bash"], tool_bindings=tool_bindings)
        ],
        checkpointer=checkpointer,
      )
      runtime = self.make_runtime(agent, self.store, tool_bindings=tool_bindings)
      try:
        thread = await runtime.threads.create_thread()
        first = await runtime.runs.start_run(thread, "What day is it today?")
        self.assertEqual((await runtime.runs.wait_run(first))["status"], "interrupted")
        initial_facts = await runtime.runs.list_run_events(thread, first.run_id)
        error_fact = next(e for e in initial_facts if e["event_key"] == "tool:time-1")
        self.assertNotIn("artifact", error_fact["content"])
        self.assertEqual(error_fact["content"]["status"], "error")
        self.assertEqual(bash_commands, [])
        pending = next(
          e for e in initial_facts if e["event_type"] == "approval_required"
        )
        responses = {
          request["id"]: {"decisions": [{"type": "approve"}]}
          for request in pending["content"]["interrupts"]
        }
        resumed = await runtime.runs.resume_run(thread, first.run_id, responses)
        self.assertEqual(resumed.run_id, first.run_id)
        self.assertEqual((await runtime.runs.wait_run(resumed))["status"], "completed")
        final_facts = await runtime.runs.list_run_events(thread, first.run_id)
        self.assertEqual(bash_commands, ["date /t"])
        self.assertEqual(
          [e for e in final_facts if e["event_key"] == "tool:time-1"], [error_fact]
        )
        messages = [e for e in final_facts if e["category"] == "message"]
        self.assertEqual(len(messages), 6)
        self.assertEqual(len({e["event_key"] for e in messages}), len(messages))
        self.assertEqual(messages[-1]["content"]["content"], "Wednesday")
      finally:
        await runtime.lifecycle.shutdown()
