import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_fixtures import make_builtin_agent_library
from langchain.agents.middleware import HumanInTheLoopMiddleware
from langchain_core.messages import HumanMessage
from runtime_fixtures import assemble_test_runtime, deterministic_agent
from shikigen.app_config import AppConfig, McpConfig, ModelConfig, StorageConfig
from shikigen.contracts.runs import (
  ExecutionStopped,
  RunNotFound,
  ThreadBusy,
  ThreadNotFound,
)
from shikigen.core.agent_assembly import RunAgentAssembly
from shikigen.core.execution import ExecutionOutcome, ExecutionReason
from shikigen.core.tool_assembly import create_builtin_registry
from shikigen.persistence import ChatStore
from shikigen.runtime.composition import Runtime, open_runtime
from shikigen.runtime.run_transitions import RunTransitions
from test_loop import BlockingAgent, FailingAgent, MessageAgent


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.path = Path(self.directory.name) / "runs.db"
    self.store = await ChatStore.open(self.path)
    self.addAsyncCleanup(self.store.close)
    self.runtime = assemble_test_runtime(
      config=AppConfig(
        agent_library=make_builtin_agent_library(), model=ModelConfig(), mcp=McpConfig()
      ),
      agent=MessageAgent(),
      chat_store=self.store,
    )
    self.addAsyncCleanup(self.runtime.lifecycle.shutdown)
    self.thread_id = await self.runtime.threads.create_thread(
      user_id="user", title="title"
    )

  async def test_unobserved_run_commits_and_remains_readable_after_removal(self):
    execution = await self.runtime.runs.start_run(self.thread_id, "hello")
    row = await self.runtime.runs.wait_run(execution)
    self.assertEqual(row["status"], "completed")
    self.assertIsNone(self.runtime.executions.get(self.thread_id, execution.run_id))
    self.assertEqual(await self.runtime.runs.wait_run(execution), row)
    messages = await self.runtime.runs.list_run_messages(
      self.thread_id, execution.run_id
    )
    self.assertEqual([m["content"]["content"] for m in messages], ["hello"])
    facts = await self.runtime.runs.list_run_events(self.thread_id, execution.run_id)
    self.assertEqual(
      [f["event_type"] for f in facts],
      [
        "run_running",
        "human_message",
        "run_completed",
      ],
    )
    threads = await self.runtime.threads.list_threads(limit=20)
    self.assertEqual(
      (threads["data"][0]["user_id"], threads["data"][0]["title"]), ("user", "title")
    )

  async def test_waiter_cancellation_does_not_stop_execution_or_settlement(self):
    entered, release = asyncio.Event(), asyncio.Event()
    transitions = self.runtime.runs._transitions
    original = transitions.settle_execution

    async def settle(*args, **kwargs):
      entered.set()
      await release.wait()
      return await original(*args, **kwargs)

    with patch.object(transitions, "settle_execution", side_effect=settle):
      execution = await self.runtime.runs.start_run(self.thread_id, "hello")
      waiter = asyncio.create_task(self.runtime.runs.wait_run(execution))
      await asyncio.wait_for(entered.wait(), 2)
      waiter.cancel()
      with self.assertRaises(asyncio.CancelledError):
        await waiter
      self.assertFalse(execution.task.done())
      self.assertFalse(execution.abort_event.is_set())
      self.assertEqual(
        (await self.runtime.runs.read_run(self.thread_id, execution.run_id))["status"],
        "running",
      )
      release.set()
      self.assertEqual(
        (await self.runtime.runs.wait_run(execution))["status"], "completed"
      )

  async def test_cancelled_start_caller_does_not_leave_a_committed_orphan(self):
    entered, release = asyncio.Event(), asyncio.Event()
    original = self.runtime.runs._transitions.create_run

    async def create(**kwargs):
      result = await original(**kwargs)
      entered.set()
      await release.wait()
      return result

    with patch.object(self.runtime.runs._transitions, "create_run", side_effect=create):
      starter = asyncio.create_task(
        self.runtime.runs.start_run(self.thread_id, "hello")
      )
      await asyncio.wait_for(entered.wait(), 2)
      starter.cancel()
      with self.assertRaises(asyncio.CancelledError):
        await starter
      operations = tuple(self.runtime.lifecycle._operations)
      release.set()
      execution = (await asyncio.gather(*operations))[0]
      self.assertEqual(
        (await self.runtime.runs.wait_run(execution))["status"], "completed"
      )

  async def test_settlement_failure_is_reported_to_waiter_and_observer(self):
    with (
      patch.object(
        self.runtime.runs._transitions,
        "settle_execution_in_transaction",
        side_effect=OSError("disk failed"),
      ),
      self.assertLogs("shikigen.runtime.run_execution", level="ERROR"),
    ):
      execution = await self.runtime.runs.start_run(self.thread_id, "hello")
      with self.assertRaisesRegex(OSError, "disk failed"):
        await self.runtime.runs.wait_run(execution)
    events = [event async for event in execution.stream.subscribe()]
    self.assertEqual(events[-1].event, "stream_failed")
    self.assertFalse(any(e.event in ("status", "error") for e in events))
    self.assertEqual(
      (await self.runtime.runs.read_run(self.thread_id, execution.run_id))["status"],
      "running",
    )

  async def test_graph_error_is_a_committed_product_result(self):
    self.runtime.agent_service.create_run_agent.return_value = RunAgentAssembly(
      agent=FailingAgent(), tool_bindings={}
    )
    execution = await self.runtime.runs.start_run(self.thread_id, "hello")
    row = await self.runtime.runs.wait_run(execution)
    self.assertEqual(row["status"], "error")
    self.assertIn("stream setup failed", row["error"])

  async def test_task_creation_failure_settles_run_and_releases_thread(self):
    create_task = asyncio.create_task

    def fail_execution(coroutine, **kwargs):
      if kwargs.get("name", "").startswith("run:"):
        raise RuntimeError("cannot create execution task")
      return create_task(coroutine, **kwargs)

    with patch("asyncio.create_task", side_effect=fail_execution):
      with self.assertRaisesRegex(RuntimeError, "cannot create execution task"):
        await self.runtime.runs.start_run(self.thread_id, "hello")
    messages = await self.runtime.threads.list_thread_messages(self.thread_id)
    run_id = messages[0]["run_id"]
    run = await self.runtime.runs.read_run(self.thread_id, run_id)
    self.assertEqual(run["status"], "error")
    self.assertEqual(run["error_code"], "execution_failed")
    self.assertIsNone(self.runtime.executions.get(self.thread_id, run_id))
    facts = await self.runtime.runs.list_run_events(self.thread_id, run_id)
    self.assertEqual(facts[-1]["event_type"], "run_error")
    next_execution = await self.runtime.runs.start_run(self.thread_id, "retry")
    self.assertEqual(
      (await self.runtime.runs.wait_run(next_execution))["status"], "completed"
    )

  async def test_shutdown_commits_cancellation_and_releases_execution(self):
    self.runtime.agent_service.create_run_agent.return_value = RunAgentAssembly(
      agent=BlockingAgent(), tool_bindings={}
    )
    execution = await self.runtime.runs.start_run(self.thread_id, "hello")
    await self.runtime.lifecycle.shutdown()
    await self.runtime.lifecycle.shutdown()
    self.assertEqual(
      (await self.runtime.runs.wait_run(execution))["status"], "cancelled"
    )
    self.assertEqual(
      (await self.runtime.runs.read_run(self.thread_id, execution.run_id))["status"],
      "cancelled",
    )
    self.assertTrue(execution.abort_event.is_set())
    facts = await self.runtime.runs.list_run_events(self.thread_id, execution.run_id)
    self.assertEqual(sum(fact["event_type"] == "run_cancelled" for fact in facts), 1)
    self.assertIsNone(self.runtime.executions.get(self.thread_id, execution.run_id))
    with self.assertRaisesRegex(RuntimeError, "shutting down"):
      await self.runtime.runs.start_run(self.thread_id, "again")

  async def test_application_errors_do_not_depend_on_http(self):
    with self.assertRaises(ThreadNotFound):
      await self.runtime.runs.start_run("missing", "hello")
    with self.assertRaises(RunNotFound):
      await self.runtime.runs.read_run(self.thread_id, "missing")
    self.runtime.agent_service.create_run_agent.return_value = RunAgentAssembly(
      agent=BlockingAgent(), tool_bindings={}
    )
    execution = await self.runtime.runs.start_run(self.thread_id, "hello")
    with self.assertRaises(ThreadBusy):
      await self.runtime.runs.start_run(self.thread_id, "again")
    with self.assertRaises(RunNotFound):
      await self.runtime.runs.read_run("other", execution.run_id)

  async def test_agent_preparation_failure_settles_run_and_releases_thread(self):
    self.runtime.agent_service.create_run_agent.side_effect = OSError(
      "agent unavailable"
    )
    execution = await self.runtime.runs.start_run(self.thread_id, "hello")
    snapshot = await self.runtime.runs.wait_run(execution)
    self.assertEqual(snapshot["status"], "error")
    events = await self.runtime.runs.list_run_events(self.thread_id, execution.run_id)
    self.assertEqual(
      [e["event_type"] for e in events], ["run_running", "human_message", "run_error"]
    )
    messages = await self.runtime.runs.list_run_messages(
      self.thread_id, execution.run_id
    )
    self.assertEqual([m["content"]["content"] for m in messages], ["hello"])
    self.runtime.agent_service.create_run_agent.side_effect = None
    self.runtime.agent_service.create_run_agent.return_value = RunAgentAssembly(
      agent=MessageAgent(), tool_bindings={}
    )
    following = await self.runtime.runs.start_run(self.thread_id, "try again")
    self.assertEqual(
      (await self.runtime.runs.wait_run(following))["status"], "completed"
    )


class TransactionTests(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    path = Path(self.directory.name) / "runs.db"
    self.first = await ChatStore.open(path)
    self.addAsyncCleanup(self.first.close)
    self.second = await ChatStore.open(path)
    self.addAsyncCleanup(self.second.close)
    await self.first.create_thread("thread")

  async def create(self, store, run_id):
    await RunTransitions(store).create_run(
      thread_id="thread",
      run_id=run_id,
      entry_message=HumanMessage(id=f"human:{run_id}", content="hello"),
    )

  async def test_two_connections_cannot_create_two_active_runs(self):
    results = await asyncio.gather(
      self.create(self.first, "first"),
      self.create(self.second, "second"),
      return_exceptions=True,
    )
    self.assertEqual(sum(isinstance(r, ThreadBusy) for r in results), 1)
    self.assertEqual(sum(r is None for r in results), 1)

  async def test_commit_failure_rolls_back_and_releases_transaction(self):
    with patch.object(
      self.first._connection, "commit", side_effect=OSError("commit failed")
    ):
      with self.assertRaisesRegex(OSError, "commit failed"):
        await self.create(self.first, "run")
    self.assertIsNone(await self.second.get_run("run", "thread"))
    self.assertEqual(await self.second.list_thread_messages("thread"), [])
    with self.assertRaises(RunNotFound):
      await self.second.list_run_events("thread", "run")
    # 同一连接可重新开启事务，失败的入口消息身份与事件序号没有残留。
    await self.create(self.first, "run")
    facts = await self.second.list_run_events("thread", "run")
    self.assertEqual([e["seq"] for e in facts], [1, 2])

  async def test_creation_failure_and_cancellation_roll_back_all_facts(self):
    for error in (OSError("disk failed"), asyncio.CancelledError()):
      with self.subTest(error=type(error)):
        writer = self.first._events.write_message_in_transaction

        async def write_then_fail(*, writer=writer, error=error, **kwargs):
          await writer(**kwargs)
          raise error

        with patch.object(
          self.first._events,
          "write_message_in_transaction",
          side_effect=write_then_fail,
        ):
          with self.assertRaises(type(error)):
            await self.create(self.first, "run")
        self.assertIsNone(await self.second.get_run("run", "thread"))
        self.assertEqual(await self.second.list_thread_messages("thread"), [])
    await self.create(self.first, "run")

  async def test_first_committed_terminal_wins_and_is_not_duplicated(self):
    for first_reason, second_reason in (
      (ExecutionReason.ABORTED, ExecutionReason.COMPLETED),
      (ExecutionReason.COMPLETED, ExecutionReason.ABORTED),
    ):
      run_id = str(first_reason)
      await self.create(self.first, run_id)
      first = await RunTransitions(self.first).settle_execution(
        thread_id="thread",
        run_id=run_id,
        outcome=ExecutionOutcome(first_reason),
      )
      second = await RunTransitions(self.second).settle_execution(
        thread_id="thread",
        run_id=run_id,
        outcome=ExecutionOutcome(second_reason),
      )
      self.assertEqual(first, second)
      facts = await self.first.list_run_events("thread", run_id)
      self.assertEqual(len(facts), 3)

  async def test_failed_settlement_rolls_back_state_and_lifecycle(self):
    await self.create(self.first, "run")
    with patch.object(
      self.first._events, "insert_fact", side_effect=OSError("disk failed")
    ):
      with self.assertRaises(OSError):
        await RunTransitions(self.first).settle_execution(
          thread_id="thread",
          run_id="run",
          outcome=ExecutionOutcome(ExecutionReason.COMPLETED),
        )
    self.assertEqual((await self.second.get_run("run", "thread"))["status"], "running")
    self.assertEqual(len(await self.second.list_run_events("thread", "run")), 2)

  async def test_same_connection_read_waits_for_commit(self):
    await self.create(self.first, "run")
    entered, release = asyncio.Event(), asyncio.Event()
    original = self.first._events.insert_fact

    async def insert(*args):
      await original(*args)
      entered.set()
      await release.wait()

    with patch.object(self.first._events, "insert_fact", side_effect=insert):
      writer = asyncio.create_task(
        RunTransitions(self.first).settle_execution(
          thread_id="thread",
          run_id="run",
          outcome=ExecutionOutcome(ExecutionReason.COMPLETED),
        )
      )
      await asyncio.wait_for(entered.wait(), 2)
      reader = asyncio.create_task(self.first.get_run("run", "thread"))
      await asyncio.sleep(0)
      self.assertFalse(reader.done())
      self.assertEqual(
        (await self.second.get_run("run", "thread"))["status"], "running"
      )
      release.set()
      await writer
      self.assertEqual((await reader)["status"], "completed")


class CompositionTests(unittest.IsolatedAsyncioTestCase):
  async def test_two_live_runtimes_bind_their_own_workspace_tools(self):
    with tempfile.TemporaryDirectory() as directory:
      configs = []
      for name in ("first", "second"):
        root = Path(directory) / name
        root.mkdir()
        (root / "note.txt").write_text(name, encoding="utf-8")
        configs.append(
          AppConfig(
            agent_library=make_builtin_agent_library(),
            model=ModelConfig(),
            mcp=McpConfig(),
            workspace_root=str(root),
            storage=StorageConfig(path=str(root / "runs.db")),
          )
        )
      registries = []

      def capture_tools(workspace_root):
        registry = create_builtin_registry(workspace_root)
        registries.append(registry)
        return registry

      with patch(
        "shikigen.runtime.composition.create_builtin_registry", new=capture_tools
      ):
        async with open_runtime(configs[0]), open_runtime(configs[1]):
          self.assertEqual(
            [r.tools["read_file"].invoke({"path": "note.txt"}) for r in registries],
            ["first", "second"],
          )
          for registry, config in zip(registries, configs, strict=True):
            registry.tools["write_file"].invoke(
              {"path": "output.txt", "content": config.workspace_root}
            )
            self.assertEqual(
              (Path(config.workspace_root) / "output.txt").read_text(encoding="utf-8"),
              config.workspace_root,
            )

  async def asyncSetUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.path = Path(self.directory.name) / "runs.db"
    self.config = AppConfig(
      agent_library=make_builtin_agent_library(),
      model=ModelConfig(),
      mcp=McpConfig(),
      storage=StorageConfig(path=str(self.path)),
    )

  async def test_independent_process_blocks_http_imports(self):
    process = await asyncio.create_subprocess_exec(
      sys.executable,
      str(Path(__file__).with_name("runtime_no_http.py")),
      str(self.path),
      cwd=self.path.parent,
      stdout=asyncio.subprocess.PIPE,
      stderr=asyncio.subprocess.PIPE,
    )
    try:
      stdout, stderr = await asyncio.wait_for(process.communicate(), 30)
    finally:
      if process.returncode is None:
        process.kill()
        await process.wait()
    self.assertEqual(process.returncode, 0, stderr.decode())
    self.assertIn(b"NO_HTTP_RUNTIME_OK", stdout)

  async def test_real_graph_tool_messages_and_reopened_runtime(self):
    with patch("shikigen.core.agent._create_lead_graph", new=deterministic_agent):
      async with open_runtime(self.config) as runtime:
        thread_id = await runtime.threads.create_thread()
        execution = await runtime.runs.start_run(thread_id, "1 + 2")
        row = await runtime.runs.wait_run(execution)
        self.assertEqual(row["status"], "completed")
        messages = await runtime.runs.list_run_messages(thread_id, execution.run_id)
        self.assertEqual(
          [m["content"]["type"] for m in messages], ["human", "ai", "tool", "ai"]
        )
        self.assertEqual(messages[2]["content"]["content"], "3")
        self.assertEqual(messages[3]["content"]["content"], "3")
        events = [event async for event in execution.stream.subscribe()]
        self.assertEqual(events[-1].data, {"status": "completed"})
        self.assertTrue(
          any(
            e.event == "durable_event" and e.data["event_type"] == "tool_message"
            for e in events
          )
        )
    with patch("shikigen.core.agent._create_lead_graph", new=deterministic_agent):
      async with open_runtime(self.config) as runtime:
        self.assertEqual(await runtime.runs.read_run(thread_id, execution.run_id), row)
        self.assertEqual(
          await runtime.runs.list_run_messages(thread_id, execution.run_id), messages
        )

  async def test_pause_commits_checkpoint_and_remains_busy_after_resource_removal(self):
    async def factory(**kwargs):
      kwargs["middlewares"] = [HumanInTheLoopMiddleware(interrupt_on={"add": True})]
      return await deterministic_agent(**kwargs)

    with patch("shikigen.core.agent._create_lead_graph", new=factory):
      async with open_runtime(self.config) as runtime:
        thread_id = await runtime.threads.create_thread()
        execution = await runtime.runs.start_run(thread_id, "1 + 2")
        row = await runtime.runs.wait_run(execution)
        self.assertEqual(row["status"], "interrupted")
        self.assertIsNone(row["completed_at"])
        self.assertIsNone(runtime.executions.get(thread_id, execution.run_id))
        facts = await runtime.runs.list_run_events(thread_id, execution.run_id)
        pause = facts[-2]["content"]
        self.assertTrue(pause["checkpoint"]["configurable"]["checkpoint_id"])
        self.assertTrue(pause["interrupts"][0]["id"])
        events = [event async for event in execution.stream.subscribe()]
        self.assertEqual(events[-1].data, {"status": "interrupted"})
        self.assertEqual([e.data for e in events if e.event == "durable_event"], facts)
        with self.assertRaises(ThreadBusy):
          await runtime.runs.start_run(thread_id, "another")

  async def test_initialization_failure_closes_store_and_checkpointer(self):
    captured = {}

    async def fail(runtime):
      captured["checkpointer"] = runtime.checkpointer
      captured["store"] = runtime.chat_store
      raise ValueError("startup failed")

    with patch.object(Runtime, "prepare_startup", new=fail):
      with self.assertRaisesRegex(ValueError, "startup failed"):
        async with open_runtime(self.config):
          self.fail("Unexpected runtime")
    with self.assertRaises(ValueError):
      await captured["store"].list_threads(limit=20)
    with self.assertRaises(ValueError):
      await captured["checkpointer"].conn.execute("SELECT 1")

  async def test_agent_construction_is_deferred_until_execution(self):
    with patch(
      "shikigen.core.agent.create_chat_model",
      side_effect=ValueError("model unavailable"),
    ) as create_model:
      async with open_runtime(self.config) as runtime:
        await runtime.agent_service.read_agent_library()
        thread_id = await runtime.threads.create_thread()
        create_model.assert_not_called()
        execution = await runtime.runs.start_run(thread_id, "首次执行才装配模型")
        run = await runtime.runs.wait_run(execution)
        self.assertEqual(run["status"], "error")
        self.assertEqual(run["error"], "model unavailable")
        self.assertEqual(run["error_code"], "execution_failed")
        self.assertIsNone(runtime.executions.get(thread_id, execution.run_id))
        create_model.assert_called_once()

  async def test_agent_construction_failure_retries_settlement_without_rebuilding(self):
    failed = asyncio.Event()
    with patch(
      "shikigen.core.agent.create_chat_model",
      side_effect=ValueError("model unavailable"),
    ) as create_model:
      async with open_runtime(self.config) as runtime:
        original = runtime.runs._transitions.settle_execution_in_transaction

        async def fail_once(*args, **kwargs):
          if not failed.is_set():
            failed.set()
            raise OSError("settlement temporarily unavailable")
          return await original(*args, **kwargs)

        thread_id = await runtime.threads.create_thread()
        with patch.object(
          runtime.runs._transitions,
          "settle_execution_in_transaction",
          side_effect=fail_once,
        ):
          execution = await runtime.runs.start_run(
            thread_id, "保留装配失败的结算所有者"
          )
          await asyncio.wait_for(failed.wait(), 3)
          run = await asyncio.wait_for(runtime.runs.wait_run(execution), 5)
        self.assertEqual(run["status"], "error")
        self.assertEqual(run["error"], "model unavailable")
        self.assertFalse(run["usage_pending"])
        facts = await runtime.runs.list_run_events(thread_id, execution.run_id)
        self.assertEqual(sum(fact["event_type"] == "run_error" for fact in facts), 1)
        self.assertIsNone(runtime.executions.get(thread_id, execution.run_id))
        create_model.assert_called_once()

  async def test_shutdown_reclaims_agent_construction_failure_settlement(self):
    failed = asyncio.Event()
    with patch(
      "shikigen.core.agent.create_chat_model",
      side_effect=ValueError("model unavailable"),
    ) as create_model:
      async with open_runtime(self.config) as runtime:

        async def fail(*args, **kwargs):
          failed.set()
          raise OSError("settlement unavailable")

        thread_id = await runtime.threads.create_thread()
        with patch.object(
          runtime.runs._transitions, "settle_execution_in_transaction", side_effect=fail
        ):
          execution = await runtime.runs.start_run(
            thread_id, "关闭期间仍未完成失败结算"
          )
          await asyncio.wait_for(failed.wait(), 3)
          await asyncio.wait_for(runtime.lifecycle.shutdown(), 3)
        with self.assertRaises(ExecutionStopped):
          await runtime.runs.wait_run(execution)
        self.assertEqual(
          (await runtime.runs.read_run(thread_id, execution.run_id))["status"],
          "running",
        )
        self.assertIsNone(runtime.executions.get(thread_id, execution.run_id))
        create_model.assert_called_once()

  async def test_context_exit_reclaims_graph_before_closing_storage(self):
    for caller_fails in (False, True):
      with self.subTest(caller_fails=caller_fails):
        entered, cleaned = asyncio.Event(), asyncio.Event()
        captured = {}

        async def factory(
          captured=captured, entered=entered, cleaned=cleaned, **kwargs
        ):
          checkpointer = kwargs["checkpointer"]
          captured.update(checkpointer=checkpointer)

          class Agent(BlockingAgent):
            async def astream_events(self, *args, **params):
              stream = await super().astream_events(*args, **params)

              class Context:
                async def __aenter__(self):
                  entered.set()
                  return stream

                async def __aexit__(self, *args):
                  await captured["store"].list_threads(limit=20)
                  await checkpointer.conn.execute("SELECT 1")
                  cleaned.set()

              return Context()

          return Agent()

        try:
          with patch("shikigen.core.agent._create_lead_graph", new=factory):
            async with open_runtime(self.config) as runtime:
              captured["store"] = runtime.chat_store
              thread_id = await runtime.threads.create_thread()
              execution = await runtime.runs.start_run(thread_id, "hello")
              await asyncio.wait_for(entered.wait(), 2)
              if caller_fails:
                raise ValueError("caller failed")
        except ValueError as error:
          self.assertTrue(caller_fails)
          self.assertEqual(str(error), "caller failed")
        self.assertTrue(cleaned.is_set())
        self.assertTrue(execution.task.done())
        with self.assertRaises(ValueError):
          await captured["store"].list_threads(limit=20)
        with self.assertRaises(ValueError):
          await captured["checkpointer"].conn.execute("SELECT 1")
