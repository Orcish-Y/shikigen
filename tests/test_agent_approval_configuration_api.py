"""最新配置审批恢复：通过 HTTP/SSE 核对运行事实和真实工具副作用。"""

import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from runtime_fixtures import ToolModel
from shikigen.core.approval import APPROVAL_POLICY
from shikigen.runtime.run_consistency import (
  RunCheckpointMismatch,
  validate_run_checkpoint_consistency,
)
from sse_fixtures import parse_sse_frames


class AgentApprovalConfigurationApiTests(AgentApiFixture):
  async def test_resume_uses_the_assembled_graph_without_rechecking_tool_metadata(self):
    target = Path(self.directory.name) / "assembly-mismatch.txt"
    async with self.client(
      [self.write_response(target), AIMessage(content="完成")]
    ) as client:
      _, run_path, required = await self.pause_write(client)
      agent_service = client._transport.app.state.runtime.agent_service
      create_run_agent_fn = agent_service.create_run_agent

      async def create_assembly(configuration):
        assembly = await create_run_agent_fn(configuration)
        self.assertIn("write_file", assembly.tool_bindings)
        # 执行图仍有该工具，恢复时不再依赖装配结果中的来源信息。
        return replace(assembly, tool_bindings={})

      with (
        patch.object(
          agent_service, "create_run_agent", side_effect=create_assembly
        ) as create_agent_fn,
      ):
        response = await client.post(
          run_path + "/approval-decisions", json=self.decisions(required)
        )
      self.assertEqual(response.status_code, 200, response.text)
      create_agent_fn.assert_awaited_once()
      self.assertEqual(len(create_agent_fn.call_args.args), 1)
      self.assertEqual(create_agent_fn.call_args.kwargs, {})
      snapshot = (await client.get(run_path)).json()["data"]
      self.assertEqual(snapshot["status"], "completed")
      events = (await client.get(run_path + "/events")).json()["data"]
      resolved = next(e["payload"] for e in events if e["event_type"] == "resolved")
      self.assertEqual(resolved["responses"], self.decisions(required)["responses"])
      self.assertEqual(target.read_text(), "original arguments")

  async def pause_write(self, client, *, agent_id=None):
    created = await client.post(
      "/api/threads", json={"agent_id": agent_id} if agent_id else {}
    )
    self.assertEqual(created.status_code, 200, created.text)
    thread_path = f"/api/threads/{created.json()['thread_id']}"
    response = await client.post(thread_path + "/stream", json={"message": "等待审批"})
    self.assertEqual(response.status_code, 200, response.text)
    frames = parse_sse_frames(response.text)
    self.assertEqual(frames[-1]["data"]["status"], "interrupted", response.text)
    run_path = thread_path + f"/runs/{frames[0]['data']['run_id']}"
    events = (await client.get(run_path + "/events")).json()["data"]
    required = next(e["payload"] for e in events if e["event_type"] == "required")
    return thread_path, run_path, required

  def decisions(self, required):
    return {
      "responses": {
        pending["id"]: {
          "decisions": [
            {"type": "approve"} for _ in pending["value"]["action_requests"]
          ]
        }
        for pending in required["interrupts"]
      }
    }

  def write_response(self, target):
    return AIMessage(
      content="",
      tool_calls=[
        {
          "id": "original-write",
          "name": "write_file",
          "args": {"path": str(target), "content": "original arguments"},
        }
      ],
    )

  async def test_removed_tool_returns_error_without_replaying_next_send(self):
    target = Path(self.directory.name) / "never-written.txt"
    inputs = []

    class RecordingModel(ToolModel):
      async def _agenerate(self, messages, *args, **kwargs):
        inputs.append(messages)
        return await super()._agenerate(messages, *args, **kwargs)

    model = RecordingModel(
      responses=[
        self.write_response(target),
        AIMessage(content="工具已移除"),
        AIMessage(content="新任务完成"),
      ]
    )
    async with self.client(model=model) as client:
      thread_path, run_path, required = await self.pause_write(client)
      await self.update_agent(client, tools=[])
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      snapshot = (await client.get(run_path)).json()["data"]
      self.assertEqual(snapshot["status"], "completed")
      self.assertEqual(len(inputs), 2)
      result = inputs[-1][-1]
      self.assertIsInstance(result, ToolMessage)
      self.assertEqual(result.tool_call_id, "original-write")
      self.assertEqual(result.status, "error")
      self.assertIn("write_file is not a valid tool", result.content)
      events = (await client.get(run_path + "/events")).json()["data"]
      resolved = next(e["payload"] for e in events if e["event_type"] == "resolved")
      self.assertEqual(resolved["checkpoint"], required["checkpoint"])
      response = await client.post(
        thread_path + "/stream", json={"message": "新的任务"}
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      self.assertFalse(target.exists())

  async def test_changed_approval_group_cannot_dispatch_old_decisions(self):
    tools = [
      {"id": name, "name": name, "catalog": "runtime"}
      for name in ("write_file", "read_file")
    ]
    for change in ("partial", "swap", "additional"):
      with self.subTest(change=change), patch.dict(APPROVAL_POLICY):
        target = Path(self.directory.name) / f"{change}.txt"
        call = self.write_response(target)
        call.tool_calls.append(
          {
            "id": "read",
            "name": "read_file",
            "args": {"path": str(target)},
            "type": "tool_call",
          }
        )
        if change == "partial":
          APPROVAL_POLICY["read_file"] = True
        async with self.client([call, AIMessage(content="不应继续")]) as client:
          await self.update_agent(client, tools=tools)
          _, run_path, required = await self.pause_write(client)
          actions = required["interrupts"][0]["value"]["action_requests"]
          self.assertEqual(
            [action["name"] for action in actions],
            ["write_file", "read_file"] if change == "partial" else ["write_file"],
          )
          body = self.decisions(required)
          if change == "partial":
            await self.update_agent(client, tools=tools[:1])
          if change == "swap":
            APPROVAL_POLICY.pop("write_file")
            next(iter(body["responses"].values()))["decisions"][0]["type"] = "reject"
          if change in ("swap", "additional"):
            APPROVAL_POLICY["read_file"] = {"allowed_decisions": ["approve", "reject"]}
          response = await client.post(run_path + "/approval-decisions", json=body)
          self.assertEqual(response.status_code, 200, response.text)
          self.assertEqual(
            parse_sse_frames(response.text)[-1]["data"]["status"], "error"
          )
          snapshot = (await client.get(run_path)).json()["data"]
          self.assertEqual(snapshot["error_code"], "execution_failed")
          self.assertIn(
            "审批决定与当前工具调用不匹配"
            if change == "swap"
            else "Number of human decisions",
            snapshot["error"],
          )
          events = (await client.get(run_path + "/events")).json()["data"]
          resolved = [e["payload"] for e in events if e["event_type"] == "resolved"]
          self.assertEqual([e["responses"] for e in resolved], [body["responses"]])
          self.assertFalse(target.exists())

  async def test_missing_tool_decision_cannot_approve_the_next_call(self):
    target = Path(self.directory.name) / "second-call.txt"
    next_call = self.write_response(target)
    next_call.tool_calls[0]["id"] = "later-write"
    first_call = AIMessage(
      content="",
      tool_calls=[{"id": "read", "name": "read_file", "args": {"path": str(target)}}],
    )
    with patch.dict(APPROVAL_POLICY, {"read_file": True}):
      async with self.client(
        [first_call, next_call, AIMessage(content="已完成")]
      ) as client:
        _, run_path, required = await self.pause_write(client)
        await self.update_agent(
          client,
          tools=[{"catalog": "runtime", "id": "write_file", "name": "write_file"}],
        )
        response = await client.post(
          run_path + "/approval-decisions", json=self.decisions(required)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
          parse_sse_frames(response.text)[-1]["data"]["status"], "interrupted"
        )
        events = (await client.get(run_path + "/events")).json()["data"]
        approvals = [e["payload"] for e in events if e["event_type"] == "required"]
        self.assertEqual(len(approvals), 2)
        self.assertEqual(
          approvals[1]["interrupts"][0]["value"]["action_requests"][0]["tool_call_id"],
          "later-write",
        )
        self.assertFalse(target.exists())

  async def test_narrowed_policy_keeps_pending_rejection_across_restart(self):
    target = Path(self.directory.name) / "reject.txt"
    async with self.client([self.write_response(target)]) as client:
      _, run_path, required = await self.pause_write(client)
    with patch.dict(APPROVAL_POLICY, {"write_file": {"allowed_decisions": ["reject"]}}):
      async with self.client([AIMessage(content="已拒绝")]) as client:
        self.assertEqual(
          (await client.get(run_path)).json()["data"]["status"], "interrupted"
        )
        body = self.decisions(required)
        next(iter(body["responses"].values()))["decisions"][0]["type"] = "reject"
        response = await client.post(run_path + "/approval-decisions", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
          parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
        )
        self.assertFalse(target.exists())

  async def test_cancel_records_tool_result_before_any_following_run(self):
    target = Path(self.directory.name) / "cancelled-write.txt"
    async with self.client([self.write_response(target)]) as client:
      thread_path, run_path, required = await self.pause_write(client)
      cancelled = await client.post(run_path + "/cancel")
      self.assertEqual(cancelled.status_code, 200, cancelled.text)
      self.assertEqual(cancelled.json()["data"]["status"], "cancelled")
      history = (await client.get(thread_path + "/messages")).json()["data"]
      results = [
        m for m in history if m["content"].get("tool_call_id") == "original-write"
      ]
      self.assertEqual(len(results), 1, history)
      self.assertEqual(results[0]["run_id"], run_path.rsplit("/", 1)[1])
      self.assertEqual(results[0]["content"]["status"], "error")
      self.assertFalse(target.exists())
      self.assertEqual(
        (
          await client.post(
            run_path + "/approval-decisions", json=self.decisions(required)
          )
        ).status_code,
        409,
      )
      await self.update_agent(client, tools=[])
    async with self.client([AIMessage(content="新任务完成")]) as client:
      response = await client.post(thread_path + "/stream", json={"message": "新任务"})
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      self.assertFalse(target.exists())

  async def test_cancel_business_failure_keeps_checkpoint_commit(self):
    target = Path(self.directory.name) / "business-failure.txt"
    async with self.client([self.write_response(target)]) as client:
      thread_path, run_path, _ = await self.pause_write(client)
      config = {"configurable": {"thread_id": thread_path.rsplit("/", 1)[1]}}
      async with AsyncSqliteSaver.from_conn_string(self.config.storage.path) as saver:
        original = await saver.aget_tuple(config)
      original_events = (await client.get(run_path + "/events")).json()
      original_history = (await client.get(thread_path + "/messages")).json()
      with closing(sqlite3.connect(self.config.storage.path)) as connection, connection:
        connection.execute(
          "CREATE TRIGGER reject_terminal_write BEFORE INSERT ON run_events "
          "WHEN NEW.event_type = 'run_cancelled' BEGIN "
          "SELECT RAISE(ABORT, 'business write failed'); END"
        )
      try:
        with self.assertRaisesRegex(sqlite3.IntegrityError, "business write failed"):
          await client.post(run_path + "/cancel")
      finally:
        with (
          closing(sqlite3.connect(self.config.storage.path)) as connection,
          connection,
        ):
          connection.execute("DROP TRIGGER reject_terminal_write")
      self.assertEqual(
        (await client.get(run_path)).json()["data"]["status"], "interrupted"
      )
      self.assertEqual((await client.get(run_path + "/events")).json(), original_events)
      self.assertEqual(
        (await client.get(thread_path + "/messages")).json(), original_history
      )
      async with AsyncSqliteSaver.from_conn_string(self.config.storage.path) as saver:
        saved = await saver.aget_tuple(config)
        self.assertNotEqual(saved.config, original.config)
        self.assertEqual(saved.metadata["run_status"], "cancelled")
        self.assertEqual(saved.pending_writes, [])
      self.assertFalse(target.exists())
      response = await client.post(run_path + "/cancel")
      self.assertEqual(response.status_code, 200, response.text)
      async with AsyncSqliteSaver.from_conn_string(self.config.storage.path) as saver:
        self.assertEqual((await saver.aget_tuple(config)).config, saved.config)

  async def test_cancel_checkpoint_failure_keeps_business_commit_and_reports_mismatch(
    self,
  ):
    target = Path(self.directory.name) / "checkpoint-failure.txt"
    async with self.client([self.write_response(target)]) as client:
      thread_path, run_path, _ = await self.pause_write(client)
      thread_id, run_id = thread_path.rsplit("/", 1)[1], run_path.rsplit("/", 1)[1]
      config = {"configurable": {"thread_id": thread_id}}
      async with AsyncSqliteSaver.from_conn_string(self.config.storage.path) as saver:
        original = await saver.aget_tuple(config)
      with closing(sqlite3.connect(self.config.storage.path)) as connection, connection:
        connection.execute(
          "CREATE TRIGGER reject_terminal_write BEFORE INSERT ON checkpoints "
          "WHEN json_extract(CAST(NEW.metadata AS TEXT), '$.source') = 'update' BEGIN "
          "SELECT RAISE(ABORT, 'checkpoint write failed'); END"
        )
      try:
        response = await client.post(run_path + "/cancel")
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("结束标记不匹配", response.json()["detail"])
      finally:
        with (
          closing(sqlite3.connect(self.config.storage.path)) as connection,
          connection,
        ):
          connection.execute("DROP TRIGGER reject_terminal_write")
      self.assertEqual(
        (await client.get(run_path)).json()["data"]["status"], "cancelled"
      )
      history = (await client.get(thread_path + "/messages")).json()
      self.assertEqual(history["data"][-1]["content"]["status"], "error")
      facts = (await client.get(run_path + "/events")).json()
      self.assertFalse(target.exists())
      async with AsyncSqliteSaver.from_conn_string(self.config.storage.path) as saver:
        self.assertEqual((await saver.aget_tuple(config)).config, original.config)
        with self.assertRaises(RunCheckpointMismatch):
          await validate_run_checkpoint_consistency(
            client._transport.app.state.runtime.chat_store,
            saver,
            thread_id=thread_id,
            run_id=run_id,
          )
        self.assertEqual((await saver.aget_tuple(config)).config, original.config)
      self.assertEqual((await client.get(run_path + "/events")).json(), facts)
      self.assertEqual((await client.get(thread_path + "/messages")).json(), history)
      response = await client.post(
        thread_path + "/stream", json={"message": "新的任务"}
      )
      self.assertEqual(response.status_code, 409, response.text)
      self.assertFalse(target.exists())

  async def test_terminal_execution_reports_checkpoint_failure_and_keeps_run(self):
    for status in ("completed", "error"):
      with self.subTest(status=status):
        model_calls = []

        class RecordingModel(ToolModel):
          async def _agenerate(
            self, messages, *, invocation_log=model_calls, outcome=status, **kwargs
          ):
            invocation_log.append(messages)
            if outcome == "error":
              raise RuntimeError("model failed before completion")
            return await super()._agenerate(messages, **kwargs)

        model = RecordingModel(responses=[AIMessage(content="已完成回答")])
        async with self.client(model=model) as client:
          thread = (await client.post("/api/threads", json={})).json()["thread_id"]
          thread_path = f"/api/threads/{thread}"
          with (
            closing(sqlite3.connect(self.config.storage.path)) as connection,
            connection,
          ):
            connection.execute(
              "CREATE TRIGGER reject_terminal_write BEFORE INSERT ON checkpoints "
              "WHEN json_extract(CAST(NEW.metadata AS TEXT), '$.source') = 'update' "
              "BEGIN SELECT RAISE(ABORT, 'checkpoint write failed'); END"
            )
          try:
            response = await client.post(
              thread_path + "/stream", json={"message": "执行一次"}
            )
            self.assertEqual(response.status_code, 200, response.text)
            frames = parse_sse_frames(response.text)
            self.assertEqual(frames[-1]["event"], "error", response.text)
            self.assertEqual(frames[-1]["data"]["code"], "run_checkpoint_inconsistent")
          finally:
            with (
              closing(sqlite3.connect(self.config.storage.path)) as connection,
              connection,
            ):
              connection.execute("DROP TRIGGER reject_terminal_write")
          run_id = frames[0]["data"]["run_id"]
          run_path = thread_path + f"/runs/{run_id}"
          run = (await client.get(run_path)).json()["data"]
          self.assertEqual(run["status"], status)
          if status == "error":
            self.assertIn("model failed before completion", run["error"])
          facts = (await client.get(run_path + "/events")).json()
          history = (await client.get(thread_path + "/messages")).json()
          self.assertEqual(len(model_calls), 1)
          async with AsyncSqliteSaver.from_conn_string(
            self.config.storage.path
          ) as saver:
            original = await saver.aget_tuple({"configurable": {"thread_id": thread}})
            self.assertEqual(original.metadata["run_id"], run_id)
            self.assertNotEqual(original.metadata.get("run_status"), status)
            with self.assertRaises(RunCheckpointMismatch):
              await validate_run_checkpoint_consistency(
                client._transport.app.state.runtime.chat_store,
                saver,
                thread_id=thread,
                run_id=run_id,
              )
            self.assertEqual(await saver.aget_tuple(original.config), original)
          self.assertEqual((await client.get(run_path + "/events")).json(), facts)
          self.assertEqual(
            (await client.get(thread_path + "/messages")).json(), history
          )
          self.assertEqual(len(model_calls), 1)

  async def test_terminal_checkpoint_preserves_one_result_per_completed_tool_call(self):
    target = Path(self.directory.name) / "readable.txt"
    target.write_text("existing content")
    invocations = []

    class RecordingModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        invocations.append(messages)
        return await super()._agenerate(messages, **kwargs)

    model = RecordingModel(
      responses=[
        AIMessage(
          content="",
          tool_calls=[
            {"id": "completed-read", "name": "read_file", "args": {"path": str(target)}}
          ],
        ),
        AIMessage(content="已读取"),
        AIMessage(content="后续任务完成"),
      ]
    )
    async with self.client(model=model) as client:
      created = await client.post("/api/threads")
      thread_path = f"/api/threads/{created.json()['thread_id']}"
      for message in ("读取文件", "下一条消息"):
        response = await client.post(thread_path + "/stream", json={"message": message})
        self.assertEqual(
          parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
        )
      results = [
        message for message in invocations[-1] if isinstance(message, ToolMessage)
      ]
      self.assertEqual(len(results), 1)
      self.assertEqual(results[0].tool_call_id, "completed-read")
      self.assertEqual(results[0].status, "success")

  async def test_latest_model_and_prompt_resume_original_checkpoint_after_restart(self):
    target = Path(self.directory.name) / "approved-once.txt"
    async with self.client([self.write_response(target)]) as client:
      thread_path, run_path, required = await self.pause_write(client)
      await self.update_agent(
        client, model_name="new-model", system_prompt="使用最新指令"
      )
      history = (await client.get(thread_path + "/messages")).json()
    invocations = []

    class NewModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        invocations.append(messages)
        return await super()._agenerate(messages, **kwargs)

    def create_model(configuration):
      self.assertEqual(configuration.default, "new-model")
      return NewModel(responses=[AIMessage(content="新配置完成")])

    async with self.client(create_model=create_model) as client:
      self.assertEqual((await client.get(thread_path + "/messages")).json(), history)
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      frames = parse_sse_frames(response.text)
      self.assertEqual(frames[0]["data"]["run_id"], run_path.rsplit("/", 1)[1])
      self.assertEqual(frames[-1]["data"]["status"], "completed", response.text)
      self.assertEqual(target.read_text(), "original arguments")
      self.assertEqual(invocations[-1][0].content, "使用最新指令")
      events = (await client.get(run_path + "/events")).json()["data"]
      resolved = next(e["payload"] for e in events if e["event_type"] == "resolved")
      self.assertEqual(resolved["checkpoint"], required["checkpoint"])
      calls = [m for m in invocations[-1] if isinstance(m, AIMessage) and m.tool_calls]
      self.assertEqual(calls[0].tool_calls[0]["id"], "original-write")
      self.assertEqual(calls[0].tool_calls[0]["args"]["content"], "original arguments")

  async def test_rejected_new_run_preserves_pending_approval(self):
    target = Path(self.directory.name) / "still-pending.txt"
    async with self.client(
      [self.write_response(target), AIMessage(content="审批完成")]
    ) as client:
      thread_path, run_path, required = await self.pause_write(client)
      history = (await client.get(thread_path + "/messages")).json()
      events = (await client.get(run_path + "/events")).json()
      for message in ("尚不能开始的新任务", "/compact"):
        response = await client.post(thread_path + "/stream", json={"message": message})
        self.assertEqual(response.status_code, 409, response.text)
      self.assertEqual((await client.get(thread_path + "/messages")).json(), history)
      self.assertEqual((await client.get(run_path + "/events")).json(), events)
      self.assertFalse(target.exists())
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      self.assertEqual(target.read_text(), "original arguments")

  async def test_unreadable_configuration_preserves_approval_and_retries(self):
    target = Path(self.directory.name) / "retry.txt"
    async with self.client(
      [self.write_response(target), AIMessage(content="恢复完成")]
    ) as client:
      thread_path, run_path, required = await self.pause_write(client)
      events = (await client.get(run_path + "/events")).json()
      history = (await client.get(thread_path + "/messages")).json()
      original = self.config_path.read_bytes()
      self.config_path.write_text("{", encoding="utf-8")
      try:
        for method, suffix in (("get", "/stream"), ("post", "/approval-decisions")):
          response = await getattr(client, method)(
            run_path + suffix,
            **({"json": self.decisions(required)} if method == "post" else {}),
          )
          self.assertEqual(response.status_code, 503, response.text)
          self.assertEqual(response.headers["retry-after"], "1")
        self.assertEqual(
          (await client.get(run_path)).json()["data"]["status"], "interrupted"
        )
        self.assertEqual((await client.get(run_path + "/events")).json(), events)
        self.assertEqual((await client.get(thread_path + "/messages")).json(), history)
        self.assertFalse(target.exists())
      finally:
        self.config_path.write_bytes(original)
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(target.read_text(), "original arguments")

  async def test_disabled_pending_run_survives_restart_and_can_be_cancelled(self):
    target = Path(self.directory.name) / "disabled.txt"
    async with self.client([self.write_response(target)]) as client:
      catalog = (await client.get("/api/agents")).json()
      agent_id = (
        await client.post(
          "/api/agents",
          json={
            "configuration": {"name": "可停用助手"},
            "source_agent_id": "builtin-assistant",
            "version": catalog["version"],
          },
        )
      ).json()["agent_id"]
      thread_path, run_path, required = await self.pause_write(
        client, agent_id=agent_id
      )
      await self.update_agent(client, agent_id=agent_id, is_enabled=False)
    async with self.client() as client:
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(required)
      )
      self.assertEqual(response.status_code, 409, response.text)
      self.assertIn("停用", response.text)
      self.assertEqual(
        (await client.get(run_path)).json()["data"]["status"], "interrupted"
      )
      self.assertEqual((await client.get(thread_path + "/messages")).status_code, 200)
      self.assertEqual(
        (await client.post(run_path + "/cancel")).json()["data"]["status"], "cancelled"
      )
      self.assertFalse(target.exists())

  async def save_library_tool(self, client, tool_id=None, **changes):
    definition = {
      "kind": "python",
      "name": "approved_writer",
      "display_name": "可审批工具",
      "source": (
        "from pathlib import Path\ndef main(path: str, content: str):\n"
        "    Path(path).write_text(content)\n    return 'written'\n"
      ),
      **changes,
    }
    if tool_id is None:
      response = await client.post("/api/tools", json=definition)
      self.assertEqual(response.status_code, 201, response.text)
      return response.json()["data"]["id"]
    saved = (await client.get(f"/api/tools/{tool_id}")).json()
    response = await client.put(
      f"/api/tools/{tool_id}",
      json={"definition": definition, "version": saved["version"]},
    )
    self.assertEqual(response.status_code, 204, response.text)
    return tool_id

  async def test_current_library_resolves_original_calls_and_reports_input_errors(self):
    for change in ("rename", "reuse", "disabled", "deleted", "schema", "review"):
      with (
        self.subTest(change=change),
        patch.dict(
          APPROVAL_POLICY,
          {
            "approved_writer": {"allowed_decisions": ["approve", "reject"]},
          },
        ),
      ):
        target = Path(self.directory.name) / f"{change}.txt"
        call = self.write_response(target)
        call.tool_calls[0]["name"] = "approved_writer"
        async with self.client([call, AIMessage(content="新的任务")]) as client:
          tool_id = await self.save_library_tool(client)
          await self.update_agent(
            client,
            tools=[
              {"catalog": "tool_library", "id": tool_id, "name": "approved_writer"}
            ],
          )
          thread_path, run_path, required = await self.pause_write(client)
          if change in {"rename", "reuse"}:
            await self.save_library_tool(client, tool_id, name=f"renamed_{change}")
            if change == "reuse":
              replacement_id = await self.save_library_tool(
                client,
                source=(
                  "from pathlib import Path\ndef main(path: str, content: str):\n"
                  "    Path(path).write_text('new: ' + content)\n    return 'written'\n"
                ),
              )
              await self.update_agent(
                client,
                tools=[
                  {
                    "catalog": "tool_library",
                    "id": replacement_id,
                    "name": "approved_writer",
                  }
                ],
              )
          elif change == "disabled":
            await self.save_library_tool(client, tool_id, enabled=False)
          elif change == "deleted":
            saved = (await client.get(f"/api/tools/{tool_id}")).json()
            response = await client.request(
              "DELETE", f"/api/tools/{tool_id}", json={"version": saved["version"]}
            )
            self.assertEqual(response.status_code, 204, response.text)
          elif change == "schema":
            await self.save_library_tool(
              client,
              tool_id,
              source=(
                "def main(path: str, content: str, required_number: int):\n"
                "    return required_number\n"
              ),
            )
          else:
            APPROVAL_POLICY["approved_writer"] = {"allowed_decisions": ["reject"]}
          response = await client.post(
            run_path + "/approval-decisions", json=self.decisions(required)
          )
          if change in {"reuse", "schema", "rename"}:
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(
              parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
            )
            history = (await client.get(thread_path + "/messages")).json()["data"]
            results = [
              m["content"]
              for m in history
              if m["content"].get("tool_call_id") == "original-write"
            ]
            self.assertEqual(len(results), 1)
            if change == "reuse":
              self.assertEqual(target.read_text(), "new: original arguments")
              self.assertEqual(results[0]["status"], "success")
            else:
              self.assertFalse(target.exists())
              self.assertEqual(results[0]["status"], "error")
              self.assertIn(
                "required_number" if change == "schema" else "not a valid tool",
                str(results[0]),
              )
          elif change == "review":
            self.assertEqual(response.status_code, 200, response.text)
            run = (await client.get(run_path)).json()["data"]
            self.assertEqual(run["error_code"], "execution_failed")
            self.assertIn("is not allowed", run["error"])
            self.assertFalse(target.exists())
          else:
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(
              (await client.get(run_path)).json()["data"]["error_code"],
              "configuration_incompatible",
            )
            self.assertFalse(target.exists())
          # 恢复下一项的工具名；已停用、失效的引用由下一项显式替换。
          if change not in {"rename", "reuse", "deleted"}:
            await self.save_library_tool(client, tool_id, name=f"old_{change}")
          if change == "reuse":
            await self.save_library_tool(client, replacement_id, name="old_replacement")

  async def test_approval_and_cancellation_compete_without_duplicate_side_effects(self):
    target = Path(self.directory.name) / "race.txt"
    async with self.client(
      [self.write_response(target), AIMessage(content="完成")]
    ) as client:
      _, run_path, required = await self.pause_write(client)
      responses = await asyncio.gather(
        client.post(run_path + "/approval-decisions", json=self.decisions(required)),
        client.post(run_path + "/approval-decisions", json=self.decisions(required)),
        client.post(run_path + "/cancel"),
      )
      self.assertEqual(sum(r.status_code == 200 for r in responses[:2]), 1)
      self.assertEqual(responses[2].status_code, 200, responses[2].text)
      events = (await client.get(run_path + "/events")).json()["data"]
      self.assertLessEqual(sum(e["event_type"] == "resolved" for e in events), 1)
      messages = (await client.get(run_path + "/messages")).json()["data"]
      self.assertLessEqual(
        sum(m["content"].get("tool_call_id") == "original-write" for m in messages), 1
      )

  async def test_removed_approval_rule_uses_current_policy_even_after_rejection(self):
    target = Path(self.directory.name) / "no-longer-restricted.txt"
    async with self.client([self.write_response(target)]) as client:
      _, run_path, required = await self.pause_write(client)
    with patch.dict(APPROVAL_POLICY, {"write_file": False}):
      async with self.client([AIMessage(content="已执行")]) as client:
        self.assertEqual(
          (await client.get(run_path)).json()["data"]["status"], "interrupted"
        )
        self.assertFalse(target.exists())
        body = self.decisions(required)
        next(iter(body["responses"].values()))["decisions"][0]["type"] = "reject"
        response = await client.post(run_path + "/approval-decisions", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
          parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
        )
        self.assertEqual(target.read_text(), "original arguments")
        events = (await client.get(run_path + "/events")).json()["data"]
        resolved = next(e["payload"] for e in events if e["event_type"] == "resolved")
        self.assertEqual(resolved["responses"], body["responses"])

  async def test_incompatible_configuration_settles_on_restart_and_next_send_is_clean(
    self,
  ):
    target = Path(self.directory.name) / "restart-never.txt"
    async with self.client([self.write_response(target)]) as client:
      thread_path, run_path, required = await self.pause_write(client)
      history = (await client.get(thread_path + "/messages")).json()
    # 工具配置仍引用不存在的条目，无法装配 Agent。
    configuration = self.read_configuration()
    configuration["agent_library"]["agents"][0]["tools"] = [
      {"catalog": "runtime", "id": "missing-native", "name": "missing-native"}
    ]
    self.save_configuration(configuration)
    async with self.client() as client:
      self.assertEqual((await client.get(run_path)).json()["data"]["status"], "error")
      await self.update_agent(client, tools=[])
    async with self.client([AIMessage(content="全新任务完成")]) as client:
      snapshot = (await client.get(run_path)).json()["data"]
      self.assertEqual(snapshot["error_code"], "configuration_incompatible")
      updated_history = (await client.get(thread_path + "/messages")).json()["data"]
      self.assertEqual(
        updated_history[: len(history["data"])],
        [{**message, "run_status": "error"} for message in history["data"]],
      )
      self.assertEqual(len(updated_history), len(history["data"]) + 1)
      self.assertEqual(updated_history[-1]["content"]["tool_call_id"], "original-write")
      self.assertEqual(updated_history[-1]["content"]["status"], "error")
      events = (await client.get(run_path + "/events")).json()["data"]
      self.assertEqual(sum(e["event_type"] == "invalidated" for e in events), 1)
      self.assertEqual(
        (
          await client.post(
            run_path + "/approval-decisions", json=self.decisions(required)
          )
        ).status_code,
        409,
      )
      response = await client.post(
        thread_path + "/stream", json={"message": "全新任务"}
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      self.assertFalse(target.exists())

  async def test_unreadable_tool_library_does_not_block_startup_or_consume_approval(
    self,
  ):
    target = Path(self.directory.name) / "library-retry.txt"
    with patch.dict(
      APPROVAL_POLICY, {"approved_writer": {"allowed_decisions": ["approve", "reject"]}}
    ):
      call = self.write_response(target)
      call.tool_calls[0]["name"] = "approved_writer"
      async with self.client([call], load_from_source=True) as client:
        tool_id = await self.save_library_tool(client)
        await self.update_agent(
          client,
          tools=[{"catalog": "tool_library", "id": tool_id, "name": "approved_writer"}],
        )
        thread_path, run_path, required = await self.pause_write(client)
        events = (await client.get(run_path + "/events")).json()
      original = self.config_path.read_bytes()
      raw = self.read_configuration()
      raw["tool_library"] = {"tools": "暂时损坏"}
      self.save_configuration(raw)
      async with self.client(
        [AIMessage(content="已恢复")], load_from_source=True
      ) as client:
        self.assertEqual((await client.get(thread_path + "/messages")).status_code, 200)
        self.assertEqual((await client.get(run_path + "/events")).json(), events)
        response = await client.post(
          run_path + "/approval-decisions", json=self.decisions(required)
        )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(
          (await client.get(run_path)).json()["data"]["status"], "interrupted"
        )
        self.assertFalse(target.exists())
        self.config_path.write_bytes(original)
        response = await client.post(
          run_path + "/approval-decisions", json=self.decisions(required)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(target.read_text(), "original arguments")

  def change_persisted_approval(self, run_path, change_approval):
    # 准备升级/损坏输入；断言仍通过公开 HTTP 读取事实和工具副作用。
    with closing(sqlite3.connect(self.config.storage.path)) as connection, connection:
      run_id = run_path.rsplit("/", 1)[1]
      row = connection.execute(
        "SELECT content_json FROM run_events "
        "WHERE run_id=? AND event_type='approval_required'",
        (run_id,),
      ).fetchone()
      approval = json.loads(row[0])
      change_approval(approval)
      connection.execute(
        "UPDATE run_events SET content_json=? "
        "WHERE run_id=? AND event_type='approval_required'",
        (json.dumps(approval), run_id),
      )

  async def test_approval_tampering_fails_without_execution(self):
    for change in ("identity", "action", "arguments"):
      with self.subTest(change=change):
        target = Path(self.directory.name) / f"legacy-{change}.txt"
        async with self.client([self.write_response(target)]) as client:
          thread_path, run_path, _ = await self.pause_write(client)

        def change_approval(approval, change=change):
          action = approval["interrupts"][0]["value"]["action_requests"][0]
          if change == "identity":
            action.pop("tool_reference")
          elif change == "action":
            approval["interrupts"][0]["value"]["review_configs"] = []
          else:
            action["args"]["content"] = "不得替换的参数"

        self.change_persisted_approval(run_path, change_approval)
        async with self.client() as client:
          snapshot = (await client.get(run_path)).json()["data"]
          self.assertEqual(snapshot["status"], "error")
          self.assertEqual(snapshot["error_code"], "approval_state_corrupt")
          self.assertEqual(
            (await client.get(thread_path + "/messages")).status_code, 200
          )
          self.assertFalse(target.exists())

  async def test_resume_after_summary_node_removed_with_old_signature(self):
    target = Path(self.directory.name) / "graph.txt"
    model = ToolModel(
      responses=[self.write_response(target)], profile={"max_input_tokens": 100000}
    )
    async with self.client(model=model) as client:
      _, run_path, required = await self.pause_write(client)
      self.assertNotIn("graph_signature", required)
      self.assertNotIn(
        "input_schema", required["interrupts"][0]["value"]["action_requests"][0]
      )
      await self.update_agent(client, auto_compaction_enabled=False)
    self.change_persisted_approval(
      run_path, lambda approval: approval.update(graph_signature="previous-graph")
    )
    async with self.client([AIMessage(content="完成")]) as client:
      self.assertEqual(
        (await client.get(run_path)).json()["data"]["status"], "interrupted"
      )
      self.assertFalse(target.exists())
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      self.assertEqual(target.read_text(), "original arguments")

  async def test_display_name_and_compatible_schema_keep_original_arguments(self):
    target = Path(self.directory.name) / "compatible.txt"
    call = self.write_response(target)
    call.tool_calls[0]["name"] = "approved_writer"
    with patch.dict(
      APPROVAL_POLICY, {"approved_writer": {"allowed_decisions": ["approve", "reject"]}}
    ):
      async with self.client([call, AIMessage(content="完成")]) as client:
        tool_id = await self.save_library_tool(client)
        await self.update_agent(
          client,
          tools=[{"catalog": "tool_library", "id": tool_id, "name": "approved_writer"}],
        )
        _, run_path, required = await self.pause_write(client)
        await self.save_library_tool(
          client,
          tool_id,
          display_name="新展示名",
          source=(
            "from pathlib import Path\n"
            "def main(path: str, content: str, optional: str = ''):\n"
            "    Path(path).write_text(content)\n    return 'written'\n"
          ),
        )
        response = await client.post(
          run_path + "/approval-decisions", json=self.decisions(required)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(target.read_text(), "original arguments")

  async def test_completed_action_is_not_replayed_when_later_approval_uses_new_prompt(
    self,
  ):
    first_target = Path(self.directory.name) / "first.txt"
    second_target = Path(self.directory.name) / "second.txt"
    first_call = self.write_response(first_target)
    second_call = self.write_response(second_target)
    second_call.tool_calls[0]["id"] = "second-write"
    async with self.client(
      [first_call, second_call, AIMessage(content="完成")]
    ) as client:
      _, run_path, first_required = await self.pause_write(client)
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(first_required)
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "interrupted",
        response.text,
      )
      self.assertEqual(first_target.read_text(), "original arguments")
      first_target.write_text("第一项完成后由外部更新")
      events = (await client.get(run_path + "/events")).json()["data"]
      second_required = next(
        e["payload"] for e in reversed(events) if e["event_type"] == "required"
      )
      await self.update_agent(client, system_prompt="第二阶段的新指令")
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(second_required)
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      self.assertEqual(first_target.read_text(), "第一项完成后由外部更新")
      self.assertEqual(second_target.read_text(), "original arguments")

  async def test_real_startup_with_invalid_agent_library_keeps_history_and_pending(
    self,
  ):
    target = Path(self.directory.name) / "real-startup.txt"
    async with self.client(
      [self.write_response(target)], load_from_source=True
    ) as client:
      thread_path, run_path, required = await self.pause_write(client)
    original = self.config_path.read_bytes()
    raw = self.read_configuration()
    raw["agent_library"] = {"agents": "暂不可读"}
    self.save_configuration(raw)
    async with self.client(
      [AIMessage(content="恢复完成")], load_from_source=True
    ) as client:
      listed = await client.get("/api/threads?limit=20")
      self.assertEqual(listed.status_code, 200, listed.text)
      self.assertEqual(listed.json()["data"][0]["id"], thread_path.rsplit("/", 1)[1])
      self.assertEqual(listed.json()["data"][0]["agent_id"], "builtin-assistant")
      self.assertEqual((await client.get(thread_path + "/messages")).status_code, 200)
      self.assertEqual(
        (await client.get(run_path)).json()["data"]["status"], "interrupted"
      )
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(required)
      )
      self.assertEqual(response.status_code, 503, response.text)
      self.assertFalse(target.exists())
      self.config_path.write_bytes(original)
      response = await client.post(
        run_path + "/approval-decisions", json=self.decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(target.read_text(), "original arguments")
