"""智能体删除、会话历史与运行接收的公开接口验收。"""

import asyncio
import sqlite3
import threading
from contextlib import AsyncExitStack, closing
from pathlib import Path
from unittest.mock import patch

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from runtime_fixtures import ToolModel
from shikigen.checkpoint.finalization import finish_checkpoint
from shikigen.contracts.tool_catalog import ToolReference
from shikigen.persistence.config_file import write_configuration
from sse_fixtures import parse_sse_frames
from test_fixed_subagents_api import build_delegation_message, build_write_file_message

WRITE_TOOL = {"catalog": "runtime", "id": "write_file", "name": "write_file"}


class AgentDeletionApiTests(AgentApiFixture):
  async def create_agent(self, client, name="备用助手", **configuration):
    catalog = (await client.get("/api/agents")).json()
    response = await client.post(
      "/api/agents",
      json={
        "configuration": {"name": name, **configuration},
        "version": catalog["version"],
      },
    )
    self.assertEqual(response.status_code, 200, response.text)
    return response.json()["agent_id"]

  async def delete_agent(self, client, agent_id, *, version=None):
    if version is None:
      version = (await client.get("/api/agents")).json()["version"]
    return await client.request(
      "DELETE", f"/api/agents/{agent_id}", json={"version": version}
    )

  async def create_thread_path(self, client, agent_id):
    response = await client.post("/api/threads", json={"agent_id": agent_id})
    self.assertEqual(response.status_code, 200, response.text)
    return f"/api/threads/{response.json()['thread_id']}"

  async def set_default_agent(self, client, agent_id):
    catalog = (await client.get("/api/agents")).json()
    response = await client.put(
      "/api/agents/default",
      json={"agent_id": agent_id, "version": catalog["version"]},
    )
    self.assertEqual(response.status_code, 204, response.text)

  async def pause_run(self, client, thread_path):
    response = await client.post(thread_path + "/stream", json={"message": "等待审批"})
    self.assertEqual(response.status_code, 200, response.text)
    frames = parse_sse_frames(response.text)
    self.assertEqual(frames[-1]["data"]["status"], "interrupted", response.text)
    run_path = thread_path + f"/runs/{frames[0]['data']['run_id']}"
    events = (await client.get(run_path + "/events")).json()["data"]
    required = next(
      event["payload"] for event in events if event["event_type"] == "required"
    )
    responses = {
      pending["id"]: {
        "decisions": [{"type": "approve"} for _ in pending["value"]["action_requests"]]
      }
      for pending in required["interrupts"]
    }
    return run_path, {"responses": responses}

  async def assert_cancelled(self, client, run_path):
    snapshot = (await client.get(run_path)).json()["data"]
    self.assertEqual(snapshot["status"], "cancelled")
    events = (await client.get(run_path + "/events")).json()["data"]
    self.assertEqual([event["event_type"] for event in events].count("invalidated"), 1)
    self.assertNotIn("resolved", [event["event_type"] for event in events])

  async def test_deleted_agent_retains_history_and_identity_after_restart(self):
    async with self.client() as client:
      agent_id = await self.create_agent(client, icon="📚", system_prompt="保留配置")
      await self.set_default_agent(client, agent_id)
      creation_response = await client.post("/api/threads")
      self.assertEqual(creation_response.status_code, 200, creation_response.text)
      creation = creation_response.json()
      self.assertEqual(set(creation), {"thread_id"})
      thread_path = f"/api/threads/{creation['thread_id']}"
      await self.set_default_agent(client, "builtin-assistant")
      detail = (await client.get(thread_path)).json()["data"]
      self.assertEqual(detail["agent_id"], agent_id)
      self.assertEqual(detail["agent_name"], "备用助手")
      self.assertEqual(detail["agent_icon"], "📚")
      response = await client.post(
        thread_path + "/stream", json={"message": "保留历史"}
      )
      frames = parse_sse_frames(response.text)
      self.assertEqual(frames[-1]["data"]["status"], "completed")
      run_path = thread_path + f"/runs/{frames[0]['data']['run_id']}"
      history = (await client.get(thread_path + "/messages")).json()
      run = (await client.get(run_path)).json()
      events = (await client.get(run_path + "/events")).json()
      response = await self.delete_agent(client, agent_id)
      self.assertEqual(response.status_code, 204, response.text)
      self.assertEqual(response.content, b"")
      self.assertEqual((await client.get(f"/api/agents/{agent_id}")).status_code, 404)
      retained = next(
        agent
        for agent in self.read_configuration()["agent_library"]["agents"]
        if agent["id"] == agent_id
      )
      self.assertTrue(retained["is_deleted"])
      self.assertEqual(retained["system_prompt"], "保留配置")

    async with self.client(load_from_source=True) as client:
      catalog = (await client.get("/api/agents")).json()
      self.assertNotIn(agent_id, [agent["id"] for agent in catalog["data"]])
      self.assertEqual(catalog["default_agent_id"], "builtin-assistant")
      self.assertNotEqual(await self.create_agent(client), agent_id)
      threads = (await client.get("/api/threads?limit=20")).json()["data"]
      thread = next(thread for thread in threads if thread_path.endswith(thread["id"]))
      self.assertEqual(thread["agent_id"], agent_id)
      self.assertEqual(thread["agent_name"], "备用助手")
      self.assertEqual(thread["agent_icon"], "📚")
      self.assertTrue(thread["agent_is_deleted"])
      detail_response = await client.get(thread_path)
      self.assertEqual(detail_response.headers["cache-control"], "no-store")
      self.assertEqual(detail_response.json()["data"], thread)
      self.assertEqual((await client.get("/api/threads/missing")).status_code, 404)
      self.assertEqual(
        (await client.post("/api/threads", json={"agent_id": agent_id})).status_code,
        409,
      )
      self.assertEqual(
        (
          await client.post(thread_path + "/stream", json={"message": "不可发送"})
        ).status_code,
        409,
      )
      self.assertEqual((await client.get(thread_path + "/messages")).json(), history)
      self.assertEqual((await client.get(run_path)).json(), run)
      self.assertEqual((await client.get(run_path + "/events")).json(), events)

  async def test_default_builtin_and_stale_version_leave_approval_pending(self):
    target = Path(self.directory.name) / "guarded.txt"
    async with self.client([build_write_file_message(target)]) as client:
      agent_id = await self.create_agent(client, tools=[WRITE_TOOL])
      thread_path = await self.create_thread_path(client, agent_id)
      run_path, _ = await self.pause_run(client, thread_path)
      version = (await client.get("/api/agents")).json()["version"]
      response = await self.delete_agent(client, "builtin-assistant")
      self.assertEqual(response.status_code, 409, response.text)
      self.assertIn("内置智能体", response.text)
      await self.update_agent(client, agent_id=agent_id, description="更新后重新确认")
      response = await self.delete_agent(client, agent_id, version=version)
      self.assertEqual(response.status_code, 409, response.text)
      self.assertIn("配置已变化", response.text)
      await self.set_default_agent(client, agent_id)
      response = await self.delete_agent(client, agent_id)
      self.assertEqual(response.status_code, 409, response.text)
      self.assertIn("先切换默认智能体", response.text)
      self.assertEqual(
        (await client.get(run_path)).json()["data"]["status"], "interrupted"
      )
      self.assertFalse(target.exists())

  async def test_delete_cancels_root_and_delegated_approvals_after_restart(self):
    targets = [
      Path(self.directory.name) / f"approval-{index}.txt" for index in range(3)
    ]
    self.config.subagents.general.tools = [ToolReference.model_validate(WRITE_TOOL)]
    responses = [
      build_write_file_message(targets[0], "main-write"),
      build_delegation_message(),
      build_write_file_message(targets[1]),
      build_write_file_message(targets[2], "other-write"),
    ]
    async with self.client(responses) as client:
      agent_id = await self.create_agent(
        client, tools=[WRITE_TOOL], delegation_enabled=True
      )
      other_id = await self.create_agent(client, "无关助手", tools=[WRITE_TOOL])
      waiting_runs = [
        await self.pause_run(client, await self.create_thread_path(client, agent_id))
        for _ in range(2)
      ]
      other_run, _ = await self.pause_run(
        client, await self.create_thread_path(client, other_id)
      )
      await self.update_agent(client, agent_id=agent_id, is_enabled=False)

    async with self.client() as client:
      response = await self.delete_agent(client, agent_id)
      self.assertEqual(response.status_code, 204, response.text)
      for run_path, decisions in waiting_runs:
        await self.assert_cancelled(client, run_path)
        response = await client.post(run_path + "/approval-decisions", json=decisions)
        self.assertEqual(response.status_code, 409, response.text)
      self.assertEqual(
        (await client.get(other_run)).json()["data"]["status"], "interrupted"
      )
      self.assertEqual((await self.delete_agent(client, agent_id)).status_code, 404)
      self.assertTrue(all(not target.exists() for target in targets))

  async def test_assembly_blocks_delete_and_preserves_pending_approval(self):
    target = Path(self.directory.name) / "mixed.txt"
    assembly_started = asyncio.Event()
    release_assembly = asyncio.Event()
    async with self.client(
      [build_write_file_message(target), AIMessage(content="完成")]
    ) as client:
      agent_id = await self.create_agent(client, tools=[WRITE_TOOL])
      waiting_path, _ = await self.pause_run(
        client, await self.create_thread_path(client, agent_id)
      )
      sending_path = await self.create_thread_path(client, agent_id)
      agents = client._transport.app.state.runtime.agent_service
      assemble_agent = agents.create_run_agent

      async def assemble_after_release(configuration):
        assembly_started.set()
        await release_assembly.wait()
        return await assemble_agent(configuration)

      with patch.object(agents, "create_run_agent", side_effect=assemble_after_release):
        send = asyncio.create_task(
          client.post(sending_path + "/stream", json={"message": "先接收"})
        )
        try:
          await asyncio.wait_for(assembly_started.wait(), 45)
          response = await asyncio.wait_for(self.delete_agent(client, agent_id), 15)
          self.assertEqual(response.status_code, 409, response.text)
          self.assertIn("有运行中的任务", response.text)
        finally:
          release_assembly.set()
          sent = await asyncio.wait_for(send, 60)
      self.assertEqual(parse_sse_frames(sent.text)[-1]["data"]["status"], "completed")
      self.assertEqual(
        (await client.get(waiting_path)).json()["data"]["status"], "interrupted"
      )
      self.assertFalse(target.exists())
      response = await self.delete_agent(client, agent_id)
      self.assertEqual(response.status_code, 204, response.text)
      await self.assert_cancelled(client, waiting_path)

  async def test_approval_accepted_first_blocks_delete_while_running(self):
    target = Path(self.directory.name) / "accepted.txt"
    resumed = asyncio.Event()
    release = asyncio.Event()

    class ApprovalModel(ToolModel):
      async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if any(message.type == "tool" for message in messages):
          resumed.set()
          await release.wait()
          return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content="完成"))]
          )
        return await super()._agenerate(messages, stop, run_manager, **kwargs)

    async with self.client(
      model=ApprovalModel(responses=[build_write_file_message(target)])
    ) as client:
      agent_id = await self.create_agent(client, tools=[WRITE_TOOL])
      run_path, decisions = await self.pause_run(
        client, await self.create_thread_path(client, agent_id)
      )
      resume = asyncio.create_task(
        client.post(run_path + "/approval-decisions", json=decisions)
      )
      try:
        await asyncio.wait_for(resumed.wait(), 45)
        response = await asyncio.wait_for(self.delete_agent(client, agent_id), 15)
        self.assertEqual(response.status_code, 409, response.text)
      finally:
        release.set()
        accepted = await asyncio.wait_for(resume, 60)
      self.assertEqual(
        parse_sse_frames(accepted.text)[-1]["data"]["status"], "completed"
      )
      self.assertEqual(target.read_text(encoding="utf-8"), "approved child")
      self.assertEqual((await self.delete_agent(client, agent_id)).status_code, 204)

  async def test_delete_admitted_first_excludes_resume_send_new_thread_and_default(
    self,
  ):
    target = Path(self.directory.name) / "not-approved.txt"
    write_started = asyncio.Event()
    release_write = threading.Event()
    loop = asyncio.get_running_loop()

    def write_after_release(path, document):
      loop.call_soon_threadsafe(write_started.set)
      if not release_write.wait(45):
        raise OSError("timed out awaiting configuration write release")
      return write_configuration(path, document)

    async with self.client([build_write_file_message(target)]) as client:
      agent_id = await self.create_agent(client, tools=[WRITE_TOOL])
      thread_path = await self.create_thread_path(client, agent_id)
      run_path, decisions = await self.pause_run(client, thread_path)
      version = (await client.get("/api/agents")).json()["version"]
      with patch(
        "shikigen.persistence.agent_store.write_configuration",
        side_effect=write_after_release,
      ):
        deletion = asyncio.create_task(
          self.delete_agent(client, agent_id, version=version)
        )
        competing = []
        try:
          await asyncio.wait_for(write_started.wait(), 45)
          racing_paths = {
            run_path + "/approval-decisions",
            run_path + "/cancel",
            thread_path + "/stream",
            "/api/threads",
            "/api/agents/default",
          }
          dispatched_paths = set()
          requests_dispatched = asyncio.Event()

          async def observe_competing_request(request):
            if request.url.path in racing_paths:
              dispatched_paths.add(request.url.path)
              if dispatched_paths == racing_paths:
                requests_dispatched.set()

          client.event_hooks["request"].append(observe_competing_request)
          competing = [
            asyncio.create_task(
              client.post(run_path + "/approval-decisions", json=decisions)
            ),
            asyncio.create_task(
              client.post(thread_path + "/stream", json={"message": "后发送"})
            ),
            asyncio.create_task(
              client.post("/api/threads", json={"agent_id": agent_id})
            ),
            asyncio.create_task(
              client.put(
                "/api/agents/default", json={"agent_id": agent_id, "version": version}
              )
            ),
            asyncio.create_task(client.post(run_path + "/cancel")),
          ]
          await asyncio.wait_for(requests_dispatched.wait(), 15)
          done, _ = await asyncio.wait(competing, timeout=0.2)
          self.assertFalse(done)
        finally:
          release_write.set()
          response, *rejections = await asyncio.wait_for(
            asyncio.gather(deletion, *competing), 60
          )
      self.assertEqual(response.status_code, 204, response.text)
      self.assertEqual(
        [response.status_code for response in rejections], [409] * 4 + [200]
      )
      await self.assert_cancelled(client, run_path)
      self.assertFalse(target.exists())

  async def test_failed_configuration_commit_retains_agent_and_completed_cancellation(
    self,
  ):
    target = Path(self.directory.name) / "replace-failed.txt"
    async with self.client([build_write_file_message(target)]) as client:
      agent_id = await self.create_agent(client, tools=[WRITE_TOOL])
      run_path, _ = await self.pause_run(
        client, await self.create_thread_path(client, agent_id)
      )
      with patch(
        "shikigen.persistence.config_file.os.replace",
        side_effect=OSError("file unavailable"),
      ):
        response = await self.delete_agent(client, agent_id)
      self.assertEqual(response.status_code, 503, response.text)
      self.assertIn("待审批运行已取消", response.text)
      self.assertEqual((await client.get(f"/api/agents/{agent_id}")).status_code, 200)
      await self.assert_cancelled(client, run_path)
      self.assertEqual((await self.delete_agent(client, agent_id)).status_code, 204)
      await self.assert_cancelled(client, run_path)
      self.assertFalse(target.exists())

  async def test_cancellation_store_failure_keeps_agent_and_reports_actual_run_state(
    self,
  ):
    for table, terminal_write, expected_status in [
      ("run_events", "NEW.event_type = 'run_cancelled'", "interrupted"),
      (
        "checkpoints",
        "json_extract(CAST(NEW.metadata AS TEXT), '$.source') = 'update'",
        "cancelled",
      ),
    ]:
      with self.subTest(table=table):
        target = Path(self.directory.name) / f"failed-{table}.txt"
        async with self.client([build_write_file_message(target)]) as client:
          agent_id = await self.create_agent(client, tools=[WRITE_TOOL])
          run_path, _ = await self.pause_run(
            client, await self.create_thread_path(client, agent_id)
          )
          with (
            closing(sqlite3.connect(self.config.storage.path)) as connection,
            connection,
          ):
            connection.execute(
              f"CREATE TRIGGER reject_cancel_write BEFORE INSERT ON {table} "
              f"WHEN {terminal_write} "
              "BEGIN SELECT RAISE(ABORT, 'cancel write failed'); END"
            )
          try:
            response = await self.delete_agent(client, agent_id)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertIn("待审批运行收尾失败", response.text)
            self.assertEqual(
              (await client.get(f"/api/agents/{agent_id}")).status_code, 200
            )
            self.assertEqual(
              (await client.get(run_path)).json()["data"]["status"], expected_status
            )
            self.assertFalse(target.exists())
          finally:
            with (
              closing(sqlite3.connect(self.config.storage.path)) as connection,
              connection,
            ):
              connection.execute("DROP TRIGGER reject_cancel_write")
          self.assertEqual((await self.delete_agent(client, agent_id)).status_code, 204)
          await self.assert_cancelled(client, run_path)

  async def test_tool_configuration_committed_during_cancellation_is_preserved(self):
    target = Path(self.directory.name) / "version-conflict.txt"
    checkpoint_started = asyncio.Event()
    release_checkpoint = asyncio.Event()

    async def finish_after_release(*args, **kwargs):
      checkpoint_started.set()
      await release_checkpoint.wait()
      await finish_checkpoint(*args, **kwargs)

    async with self.client([build_write_file_message(target)]) as client:
      agent_id = await self.create_agent(client, tools=[WRITE_TOOL])
      run_path, _ = await self.pause_run(
        client, await self.create_thread_path(client, agent_id)
      )
      with patch(
        "shikigen.runtime.run_execution.finish_checkpoint",
        side_effect=finish_after_release,
      ):
        deletion = asyncio.create_task(self.delete_agent(client, agent_id))
        try:
          await asyncio.wait_for(checkpoint_started.wait(), 45)
          tool = await client.post(
            "/api/tools",
            json={
              "kind": "http",
              "name": "unrelated_tool",
              "display_name": "独立工具",
              "url": "https://example.test/info",
            },
          )
          self.assertEqual(tool.status_code, 201, tool.text)
        finally:
          release_checkpoint.set()
          response = await asyncio.wait_for(deletion, 60)
      self.assertEqual(response.status_code, 409, response.text)
      self.assertIn("待审批运行已取消", response.text)
      self.assertEqual((await client.get(f"/api/agents/{agent_id}")).status_code, 200)
      self.assertEqual(
        (await client.get(f"/api/tools/{tool.json()['data']['id']}")).status_code, 200
      )
      await self.assert_cancelled(client, run_path)
      self.assertFalse(target.exists())

  async def test_application_shutdown_waits_for_disconnected_deletion(self):
    write_started = asyncio.Event()
    release_write = threading.Event()
    loop = asyncio.get_running_loop()

    def write_after_release(path, document):
      loop.call_soon_threadsafe(write_started.set)
      if not release_write.wait(45):
        raise OSError("timed out awaiting configuration write release")
      return write_configuration(path, document)

    async with AsyncExitStack() as runtime_context:
      client = await runtime_context.enter_async_context(self.client())
      agent_id = await self.create_agent(client)
      with patch(
        "shikigen.persistence.agent_store.write_configuration",
        side_effect=write_after_release,
      ):
        deletion = asyncio.create_task(self.delete_agent(client, agent_id))
        shutdown = None
        try:
          await asyncio.wait_for(write_started.wait(), 45)
          deletion.cancel()
          with self.assertRaises(asyncio.CancelledError):
            await deletion
          shutdown_started = asyncio.Event()

          async def close_runtime():
            shutdown_started.set()
            await runtime_context.aclose()

          shutdown = asyncio.create_task(close_runtime())
          await asyncio.wait_for(shutdown_started.wait(), 15)
          done, _ = await asyncio.wait((shutdown,), timeout=0.2)
          self.assertFalse(done)
        finally:
          release_write.set()
          if shutdown is not None:
            await asyncio.wait_for(shutdown, 60)

    async with self.client(load_from_source=True) as client:
      self.assertEqual((await client.get(f"/api/agents/{agent_id}")).status_code, 404)
      self.assertEqual((await self.delete_agent(client, agent_id)).status_code, 404)
