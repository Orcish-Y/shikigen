"""默认关系与启停管理的公开 API 验收。"""

import asyncio
import sqlite3
from pathlib import Path
from unittest.mock import patch

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from runtime_fixtures import ToolModel
from sse_fixtures import parse_sse_frames


class AgentAvailabilityApiTests(AgentApiFixture):
  async def create_agent(self, client, name="备用助手"):
    catalog = (await client.get("/api/agents")).json()
    response = await client.post(
      "/api/agents",
      json={"configuration": {"name": name}, "version": catalog["version"]},
    )
    self.assertEqual(response.status_code, 200, response.text)
    return response.json()["agent_id"]

  async def set_default(self, client, agent_id):
    catalog = (await client.get("/api/agents")).json()
    return await client.put(
      "/api/agents/default",
      json={"agent_id": agent_id, "version": catalog["version"]},
    )

  async def set_enabled(self, client, agent_id, is_enabled):
    catalog = (await client.get("/api/agents")).json()
    return await client.patch(
      f"/api/agents/{agent_id}",
      json={"is_enabled": is_enabled, "version": catalog["version"]},
    )

  async def test_default_cannot_be_disabled_by_action_or_editor(self):
    async with self.client() as client:
      agent_id = await self.create_agent(client)
      rejection_response = await self.set_enabled(client, "builtin-assistant", False)
      self.assertEqual(rejection_response.status_code, 409, rejection_response.text)
      self.assertIn("请先切换默认智能体", rejection_response.text)
      agent_snapshot = (await client.get("/api/agents/builtin-assistant")).json()
      rejection_response = await client.put(
        "/api/agents/builtin-assistant",
        json={
          "configuration": {"name": "不应保存", "is_enabled": False},
          "version": agent_snapshot["version"],
        },
      )
      self.assertEqual(rejection_response.status_code, 409, rejection_response.text)
      self.assertEqual(
        (await client.get("/api/agents/builtin-assistant")).json(), agent_snapshot
      )
      default_response = await self.set_default(client, agent_id)
      self.assertEqual(default_response.status_code, 204, default_response.text)
      self.assertEqual(default_response.content, b"")
      disable_response = await self.set_enabled(client, "builtin-assistant", False)
      self.assertEqual(disable_response.status_code, 204, disable_response.text)
      self.assertEqual(disable_response.content, b"")
      catalog = (await client.get("/api/agents")).json()
      self.assertEqual(catalog["default_agent_id"], agent_id)
      self.assertFalse(
        next(a for a in catalog["data"] if a["is_builtin"])["is_enabled"]
      )
    async with self.client() as client:
      catalog = (await client.get("/api/agents")).json()
      self.assertEqual(catalog["default_agent_id"], agent_id)
      self.assertFalse(
        next(a for a in catalog["data"] if a["is_builtin"])["is_enabled"]
      )

  async def test_disable_blocks_new_threads_and_runs_but_keeps_history(self):
    async with self.client() as client:
      agent_id = await self.create_agent(client)
      thread_id = (
        await client.post("/api/threads", json={"agent_id": agent_id})
      ).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "保留历史"}
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      history = (await client.get(f"/api/threads/{thread_id}/messages")).json()
      self.assertEqual(
        (await self.set_enabled(client, agent_id, False)).status_code, 204
      )
      self.assertEqual(
        (await client.post("/api/threads", json={"agent_id": agent_id})).status_code,
        409,
      )
      for message in ("应拒绝", "/compact"):
        rejection_response = await client.post(
          f"/api/threads/{thread_id}/stream", json={"message": message}
        )
        self.assertEqual(rejection_response.status_code, 409, rejection_response.text)
      self.assertEqual(
        (await client.get(f"/api/threads/{thread_id}/messages")).json(), history
      )
      self.assertEqual((await self.set_default(client, agent_id)).status_code, 409)
      self.assertEqual(
        (await self.set_enabled(client, agent_id, True)).status_code, 204
      )
      self.assertEqual((await self.set_default(client, agent_id)).status_code, 204)
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      threads = (await client.get("/api/threads?limit=20")).json()["data"]
      self.assertEqual(
        next(t for t in threads if t["id"] == thread_id)["agent_id"], agent_id
      )

  async def test_competing_default_and_disable_commit_once(self):
    async with self.client() as client:
      agent_id = await self.create_agent(client)
      catalog = (await client.get("/api/agents")).json()
      responses = await asyncio.gather(
        client.put(
          "/api/agents/default",
          json={"agent_id": agent_id, "version": catalog["version"]},
        ),
        client.patch(
          f"/api/agents/{agent_id}",
          json={"is_enabled": False, "version": catalog["version"]},
        ),
      )
      self.assertEqual(sorted(r.status_code for r in responses), [204, 409])
      agent_snapshot = (await client.get("/api/agents")).json()
      default_agent = next(
        a
        for a in agent_snapshot["data"]
        if a["id"] == agent_snapshot["default_agent_id"]
      )
      self.assertTrue(default_agent["is_enabled"])

  async def test_disable_does_not_wait_for_or_cancel_accepted_execution(self):
    model_entry_event, release_event = asyncio.Event(), asyncio.Event()

    class WaitingModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        model_entry_event.set()
        await release_event.wait()
        return ChatResult(
          generations=[ChatGeneration(message=AIMessage(content="运行完成"))]
        )

    async with self.client(model=WaitingModel(responses=[])) as client:
      agent_id = await self.create_agent(client)
      thread_id = (
        await client.post("/api/threads", json={"agent_id": agent_id})
      ).json()["thread_id"]
      execution = asyncio.create_task(
        client.post(f"/api/threads/{thread_id}/stream", json={"message": "开始"})
      )
      try:
        await asyncio.wait_for(model_entry_event.wait(), 5)
        disable_response = await asyncio.wait_for(
          self.set_enabled(client, agent_id, False), 5
        )
        self.assertEqual(disable_response.status_code, 204, disable_response.text)
      finally:
        release_event.set()
      response = await asyncio.wait_for(execution, 5)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )

  async def test_disabled_agent_blocks_approval_but_can_cancel_or_reenable(self):
    for decision in ("approve", "cancel"):
      with self.subTest(decision=decision):
        filename = Path(self.directory.name) / f"{decision}.txt"
        replies = [
          AIMessage(
            content="",
            tool_calls=[
              {
                "id": "write",
                "name": "write_file",
                "args": {"path": str(filename), "content": "approved"},
              }
            ],
          ),
          AIMessage(content="完成"),
        ]
        async with self.client(responses=replies) as client:
          catalog = (await client.get("/api/agents")).json()
          agent_id = (
            await client.post(
              "/api/agents",
              json={
                "configuration": {"name": "审批助手"},
                "source_agent_id": "builtin-assistant",
                "version": catalog["version"],
              },
            )
          ).json()["agent_id"]
          thread_id = (
            await client.post("/api/threads", json={"agent_id": agent_id})
          ).json()["thread_id"]
          frames = parse_sse_frames(
            (
              await client.post(
                f"/api/threads/{thread_id}/stream", json={"message": "写文件"}
              )
            ).text
          )
          self.assertEqual(frames[-1]["data"]["status"], "interrupted")
          run_id = frames[0]["data"]["run_id"]
          self.assertEqual(
            (await self.set_enabled(client, agent_id, False)).status_code, 204
          )
          if decision == "approve":
            approval_request = next(
              frame["data"]["payload"]
              for frame in frames
              if frame["event"] == "event" and frame["data"]["event_type"] == "required"
            )
            approval_path = f"/api/threads/{thread_id}/runs/{run_id}/approval-decisions"
            decisions = {
              "responses": {
                interrupt["id"]: {"decisions": [{"type": "approve"}]}
                for interrupt in approval_request["interrupts"]
              }
            }
            response = await client.post(approval_path, json=decisions)
            self.assertEqual(response.status_code, 409, response.text)
            self.assertFalse(filename.exists())
            snapshot = (
              await client.get(f"/api/threads/{thread_id}/runs/{run_id}")
            ).json()
            self.assertEqual(snapshot["data"]["status"], "interrupted")
            self.assertEqual(
              (await self.set_enabled(client, agent_id, True)).status_code, 204
            )
            response = await client.post(approval_path, json=decisions)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(
              parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
            )
            self.assertEqual(filename.read_text(), "approved")
          else:
            response = await client.post(
              f"/api/threads/{thread_id}/runs/{run_id}/cancel"
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertFalse(filename.exists())

  async def test_admission_commit_and_disabling_have_consistent_order(self):
    admission_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    connect_database = sqlite3.connect

    def observe_statement(statement):
      if (
        statement.lstrip()
        .upper()
        .startswith(("INSERT INTO THREADS", "BEGIN IMMEDIATE"))
      ):
        loop.call_soon_threadsafe(admission_event.set)

    def open_observed_database(*args, **kwargs):
      connection = connect_database(*args, **kwargs)
      connection.set_trace_callback(observe_statement)
      return connection

    # 只在外部 SQLite 边界加观察屏障，不替换 Runtime 或存储实现。
    with patch("sqlite3.connect", side_effect=open_observed_database):
      async with self.client() as client:
        agent_id = await self.create_agent(client)
        for operation in ("thread", "run"):
          with self.subTest(operation=operation):
            await self.set_enabled(client, agent_id, True)
            thread_id = (
              await client.post("/api/threads", json={"agent_id": agent_id})
            ).json()["thread_id"]
            # 外部 SQLite 写锁令接收提交暂停，验证停用不会越过尚未完成的接收。
            database = connect_database(Path(self.directory.name) / "chat.db")
            database.execute("BEGIN IMMEDIATE")
            path = (
              "/api/threads"
              if operation == "thread"
              else f"/api/threads/{thread_id}/stream"
            )
            body = (
              {"agent_id": agent_id} if operation == "thread" else {"message": "先接收"}
            )
            admission_event.clear()
            acceptance = asyncio.create_task(client.post(path, json=body))
            try:
              await asyncio.wait_for(admission_event.wait(), 5)
              disable_task = asyncio.create_task(
                self.set_enabled(client, agent_id, False)
              )
              with self.assertRaises(TimeoutError):
                await asyncio.wait_for(asyncio.shield(disable_task), 0.3)
            finally:
              database.rollback()
              database.close()
            acceptance_response, disable_response = await asyncio.wait_for(
              asyncio.gather(acceptance, disable_task), 10
            )
            self.assertEqual(
              acceptance_response.status_code, 200, acceptance_response.text
            )
            self.assertEqual(disable_response.status_code, 204, disable_response.text)
            if operation == "run":
              self.assertEqual(
                parse_sse_frames(acceptance_response.text)[-1]["data"]["status"],
                "completed",
              )
            self.assertEqual((await client.post(path, json=body)).status_code, 409)

  async def test_invalid_default_and_write_requests_preserve_saved_facts(self):
    async with self.client() as client:
      agent_id = await self.create_agent(client)
      catalog_before_write = (await client.get("/api/agents")).json()
      self.assertEqual((await self.set_default(client, "missing")).status_code, 409)
      for path, body in (
        ("/api/agents/default", {"agent_id": agent_id, "version": "stale"}),
        (
          "/api/agents/default",
          {"agent_id": None, "version": catalog_before_write["version"]},
        ),
      ):
        response = await client.put(path, json=body)
        self.assertIn(response.status_code, (409, 422), response.text)
      self.assertEqual((await client.get("/api/agents")).json(), catalog_before_write)
      configuration_document = self.read_configuration()
      configuration_document["agent_library"]["default_agent_id"] = "missing"
      self.save_configuration(configuration_document)
      invalid_default_response = await client.post("/api/threads")
      self.assertEqual(
        invalid_default_response.status_code, 503, invalid_default_response.text
      )
      self.assertIn("默认智能体", invalid_default_response.text)

  async def test_no_default_and_all_disabled_are_persistent_states(self):
    configuration_document = self.read_configuration()
    configuration_document["agent_library"]["default_agent_id"] = None
    self.save_configuration(configuration_document)
    async with self.client() as client:
      self.assertEqual((await client.post("/api/threads")).status_code, 409)
      self.assertEqual(
        (
          await client.post("/api/threads", json={"agent_id": "builtin-assistant"})
        ).status_code,
        200,
      )
      self.assertEqual(
        (await self.set_enabled(client, "builtin-assistant", False)).status_code, 204
      )
    async with self.client() as client:
      catalog = (await client.get("/api/agents")).json()
      self.assertIsNone(catalog["default_agent_id"])
      self.assertFalse(any(agent["is_enabled"] for agent in catalog["data"]))
      self.assertEqual((await client.post("/api/threads")).status_code, 409)
