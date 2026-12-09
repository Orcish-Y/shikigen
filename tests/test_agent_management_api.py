"""智能体管理通过公开 HTTP API 验收；模型是唯一替换的执行边界。"""

import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import asynccontextmanager, closing
from pathlib import Path
from unittest.mock import patch

import httpx
from agent_fixtures import make_builtin_agent_library
from langchain_core.messages import AIMessage
from runtime_fixtures import ToolModel
from shikigen.app_config import AppConfig, McpConfig, ModelConfig, load_app_config
from shikigen.persistence import ChatStore
from shikigen.runtime.composition import assemble_runtime
from sse_fixtures import parse_sse_frames

from app.server import create_app


class AgentManagementApiTests(unittest.IsolatedAsyncioTestCase):
  def setUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    self.config = AppConfig(
      agent_library=make_builtin_agent_library(),
      model=ModelConfig(default="fixture-model", provider="openai"),
      mcp=McpConfig(),
      workspace_root=self.directory.name,
      storage={"path": str(Path(self.directory.name) / "chat.db")},
    )
    self.config_path = Path(self.directory.name) / "config.json"
    self.config_path.write_text(self.config.model_dump_json(), encoding="utf-8")
    self.config = load_app_config(self.config_path)

  def read_configuration(self):
    return json.loads(self.config_path.read_text(encoding="utf-8"))

  def save_configuration(self, raw):
    self.config_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

  @asynccontextmanager
  async def client(self, responses=None):
    model = ToolModel(responses=responses or [AIMessage(content="你好，历史仍在。")])
    app = create_app()
    with (
      patch("shikigen.runtime.composition.load_app_config", return_value=self.config),
      patch("shikigen.core.agent.create_chat_model", return_value=model),
    ):
      async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
          transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client,
      ):
        yield client

  async def test_builtin_configuration_and_blank_thread_have_saved_identity(self):
    original = self.config_path.read_bytes()
    async with self.client() as client:
      response = await client.get("/api/agents")
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(response.headers["cache-control"], "no-store")
      catalog = response.json()
      self.assertEqual(len(catalog["data"]), 1)
      assistant = catalog["data"][0]
      self.assertEqual(catalog["default_agent_id"], assistant["id"])
      self.assertEqual(assistant["name"], "内置助手")
      self.assertTrue(assistant["is_builtin"])
      self.assertTrue(assistant["is_enabled"])
      self.assertFalse(assistant["is_deleted"])
      saved_library = self.read_configuration()["agent_library"]
      self.assertEqual(saved_library["agents"][0]["id"], assistant["id"])
      self.assertEqual(saved_library["default_agent_id"], assistant["id"])
      with closing(sqlite3.connect(self.config.storage.path)) as connection:
        self.assertEqual(
          connection.execute(
            "SELECT name FROM sqlite_master WHERE name IN ('agents', 'agent_settings')"
          ).fetchall(),
          [],
        )
      self.assertTrue(assistant["delegation_enabled"])
      self.assertEqual(assistant["system_prompt"], "You are a helpful assistant.")
      self.assertIsNone(saved_library["agents"][0]["model_name"])
      self.assertEqual(assistant["model_name"], "fixture-model")
      self.assertNotIn("effective_model", assistant)
      self.assertEqual(assistant["model_provider"], "openai")
      self.assertIn("write_file", [tool["name"] for tool in assistant["tools"]])
      file_tool = next(tool for tool in assistant["tools"] if tool["id"] == "read_file")
      self.assertEqual(file_tool["catalog"], "runtime")
      self.assertEqual(file_tool["kind"], "native")
      self.assertEqual(file_tool["tags"], ["文件"])
      self.assertIsNone(file_tool["unavailable_reason"])
      saved_tools = saved_library["agents"][0]["tools"]
      self.assertTrue(
        all(set(tool) == {"catalog", "id", "name"} for tool in saved_tools)
      )
      self.assertNotIn("workspace_root", assistant)
      self.assertNotIn("base_url", assistant)
      detail = await client.get(f"/api/agents/{assistant['id']}")
      self.assertEqual(detail.json()["data"], assistant)
      self.assertEqual(detail.json()["configuration"], saved_library["agents"][0])
      self.assertIsNone(detail.json()["configuration"]["model_name"])
      self.assertEqual(detail.json()["global_model_name"], "fixture-model")
      self.assertTrue(detail.json()["version"])
      self.assertEqual(detail.headers["cache-control"], "no-store")
      self.assertEqual(
        (await client.get(f"/api/agents/{assistant['id']}/configuration")).status_code,
        404,
      )
      self.assertEqual((await client.get("/api/agents/missing")).status_code, 404)
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      thread = (await client.get("/api/threads?limit=20")).json()["data"][0]
      self.assertEqual(thread["id"], thread_id)
      self.assertEqual(thread["agent_id"], assistant["id"])
      self.assertEqual(thread["agent_name"], "内置助手")
      self.assertEqual(
        (await client.get(f"/api/threads/{thread_id}/messages")).json(), {"data": []}
      )
      self.assertEqual(self.config_path.read_bytes(), original)

  def restore_legacy_schema(self):
    # 仅用于准备升级输入：删除本票新增结构，既有聊天及 checkpoint 不动。
    with closing(sqlite3.connect(self.config.storage.path)) as connection, connection:
      connection.executescript("ALTER TABLE threads DROP COLUMN agent_id;")

  async def test_legacy_history_and_pending_checkpoint_survive_repeated_upgrade(self):
    responses = [
      AIMessage(
        content="",
        tool_calls=[
          {
            "id": "legacy-write",
            "name": "write_file",
            "args": {"path": "approved.txt", "content": "历史审批继续执行"},
          }
        ],
      )
    ]
    async with self.client(responses) as client:
      blank_id = (await client.post("/api/threads")).json()["thread_id"]
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      path = f"/api/threads/{thread_id}"
      stream = await client.post(path + "/stream", json={"message": "请写入文件"})
      self.assertEqual(stream.status_code, 200, stream.text)
      frames = parse_sse_frames(stream.text)
      run_id = frames[0]["data"]["run_id"]
      self.assertEqual(frames[-1]["data"]["status"], "interrupted")
      run_path = path + f"/runs/{run_id}"
      messages = (await client.get(path + "/messages")).json()
      events = (await client.get(run_path + "/events")).json()
      snapshot = (await client.get(run_path)).json()
      approval = next(
        frame["data"]["payload"]
        for frame in frames
        if frame["event"] == "event" and frame["data"]["event_type"] == "required"
      )
      thread_summaries = (await client.get("/api/threads?limit=20")).json()["data"]
    self.restore_legacy_schema()
    for _ in range(2):
      async with self.client() as client:
        catalog = (await client.get("/api/agents")).json()
        self.assertEqual(len(catalog["data"]), 1)
        assistant_id = catalog["data"][0]["id"]
        self.assertEqual((await client.get(path + "/messages")).json(), messages)
        self.assertEqual((await client.get(run_path + "/events")).json(), events)
        self.assertEqual((await client.get(run_path)).json(), snapshot)
        current = (await client.get("/api/threads?limit=20")).json()["data"]
        self.assertEqual({thread["id"] for thread in current}, {blank_id, thread_id})
        for before, after in zip(thread_summaries, current, strict=True):
          self.assertEqual(after["agent_id"], assistant_id)
          for field in (
            "id",
            "title",
            "created_at",
            "updated_at",
            "run_id",
            "run_status",
          ):
            self.assertEqual(after[field], before[field])
    self.assertFalse((Path(self.directory.name) / "approved.txt").exists())
    async with self.client() as client:
      submission = {
        "responses": {
          interrupt["id"]: {"decisions": [{"type": "approve"}]}
          for interrupt in approval["interrupts"]
        }
      }
      resumed = await client.post(run_path + "/approval-decisions", json=submission)
      self.assertEqual(resumed.status_code, 200, resumed.text)
      resumed_frames = parse_sse_frames(resumed.text)
      self.assertEqual(resumed_frames[0]["data"]["run_id"], run_id)
      self.assertEqual(resumed_frames[-1]["data"]["status"], "completed")
      self.assertEqual(
        (Path(self.directory.name) / "approved.txt").read_text(encoding="utf-8"),
        "历史审批继续执行",
      )
      continued = await client.post(path + "/stream", json={"message": "继续对话"})
      self.assertEqual(
        parse_sse_frames(continued.text)[-1]["data"]["status"], "completed"
      )

  async def test_restart_does_not_reset_saved_configuration_or_cleared_default(self):
    async with self.client() as client:
      catalog = (await client.get("/api/agents")).json()
      assistant = catalog["data"][0]
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
    # 模拟后续票据已保存的配置。本票不提前引入编辑或启停 API。
    configuration = {
      key: value
      for key, value in assistant.items()
      if key
      not in {
        "model_provider",
        "approval_tools",
      }
    }
    configuration.update(
      name="我的内置助手",
      system_prompt="",
      model_name="saved-model",
      is_enabled=False,
      delegation_enabled=False,
      tools=[],
    )
    raw = self.read_configuration()
    raw["agent_library"] = {"agents": [configuration], "default_agent_id": None}
    self.save_configuration(raw)
    for _ in range(2):
      async with self.client() as client:
        current = (await client.get("/api/agents")).json()
        self.assertIsNone(current["default_agent_id"])
        self.assertEqual(len(current["data"]), 1)
        saved_configuration = current["data"][0]
        for field, expected in configuration.items():
          self.assertEqual(saved_configuration[field], expected)
        self.assertEqual(saved_configuration["model_name"], "saved-model")
        thread = (await client.get("/api/threads?limit=20")).json()["data"][0]
        self.assertEqual(thread["id"], thread_id)
        self.assertEqual(thread["agent_id"], assistant["id"])
        self.assertEqual(thread["agent_name"], "我的内置助手")

  async def test_concurrent_reads_use_supplied_configuration_without_writing(self):
    original = self.config_path.read_bytes()
    stores = [await ChatStore.open(self.config.storage.path) for _ in range(2)]
    for store in stores:
      self.addAsyncCleanup(store.close)
    await stores[0].create_thread("unassigned-thread")
    clients = []
    for store in stores:
      runtime = assemble_runtime(config=self.config, chat_store=store)
      self.addAsyncCleanup(runtime.lifecycle.shutdown)
      app = create_app(runtime=runtime)
      # 两个入口同时首次读取，使用测试预先准备的配置。
      app.state.runtime = runtime
      client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
      )
      self.addAsyncCleanup(client.aclose)
      clients.append(client)
    responses = await asyncio.gather(*(client.get("/api/agents") for client in clients))
    self.assertEqual([response.status_code for response in responses], [200, 200])
    self.assertEqual(responses[0].json(), responses[1].json())
    self.assertEqual(len(responses[0].json()["data"]), 1)
    self.assertEqual(self.config_path.read_bytes(), original)
    self.assertIsNone(await stores[0].get_thread_agent_id("unassigned-thread"))
    await runtime.prepare_startup()
    self.assertEqual(
      await stores[0].get_thread_agent_id("unassigned-thread"), "builtin-assistant"
    )
    self.assertEqual(self.config_path.read_bytes(), original)

  async def test_failed_initialization_rolls_back_and_retry_keeps_legacy_threads(self):
    async with self.client() as client:
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
    self.restore_legacy_schema()
    with closing(sqlite3.connect(self.config.storage.path)) as connection, connection:
      connection.executescript("""
        CREATE TRIGGER fail_agent_backfill BEFORE UPDATE ON threads
        BEGIN SELECT RAISE(ABORT, 'fixture backfill failure'); END;
      """)
    with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture backfill failure"):
      async with self.client():
        pass
    with closing(sqlite3.connect(self.config.storage.path)) as connection, connection:
      connection.execute("DROP TRIGGER fail_agent_backfill")
    async with self.client() as client:
      catalog = (await client.get("/api/agents")).json()
      self.assertEqual(len(catalog["data"]), 1)
      threads = (await client.get("/api/threads?limit=20")).json()["data"]
      self.assertEqual(len(threads), 1)
      self.assertEqual(threads[0]["id"], thread_id)
      self.assertEqual(threads[0]["agent_id"], catalog["data"][0]["id"])

  async def test_deleted_configuration_retains_history_and_rejects_execution(self):
    async with self.client() as client:
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      path = f"/api/threads/{thread_id}"
      await client.post(path + "/stream", json={"message": "保留历史"})
      history = (await client.get(path + "/messages")).json()
      raw = self.read_configuration()
      deleted_configuration = {
        **raw["agent_library"]["agents"][0],
        "id": "custom-agent",
        "name": "旧助手",
        "is_builtin": False,
        "is_deleted": True,
      }
      raw["agent_library"]["agents"].append(deleted_configuration)
      self.save_configuration(raw)
      # 创建／删除命令属于后续票据；准备已保存的软删除状态，验收读取与执行入口。
      with (
        closing(sqlite3.connect(self.config.storage.path)) as connection,
        connection,
      ):
        connection.execute(
          "UPDATE threads SET agent_id = ? WHERE id = ?",
          (deleted_configuration["id"], thread_id),
        )
      self.assertEqual(len((await client.get("/api/agents")).json()["data"]), 1)
      self.assertEqual((await client.get("/api/agents/custom-agent")).status_code, 404)
      thread = (await client.get("/api/threads?limit=20")).json()["data"][0]
      self.assertEqual(thread["agent_name"], "旧助手")
      self.assertTrue(thread["agent_is_deleted"])
      rejected = await client.post(path + "/stream", json={"message": "不应写入"})
      self.assertEqual(rejected.status_code, 409, rejected.text)
      self.assertEqual((await client.get(path + "/messages")).json(), history)
    async with self.client() as client:
      thread = (await client.get("/api/threads?limit=20")).json()["data"][0]
      self.assertEqual(thread["agent_id"], "custom-agent")
      self.assertTrue(thread["agent_is_deleted"])
      self.assertEqual((await client.get(path + "/messages")).json(), history)

  async def test_missing_configuration_is_not_created_and_can_be_supplied_later(self):
    configured = self.read_configuration()
    for missing_library in ({}, {"agent_library": None}):
      with self.subTest(missing_library=missing_library):
        raw = {
          key: value for key, value in configured.items() if key != "agent_library"
        }
        raw.update(missing_library)
        self.save_configuration(raw)
        original = self.config_path.read_bytes()
        async with self.client() as client:
          self.assertEqual((await client.get("/api/agents")).status_code, 503)
          self.assertEqual((await client.post("/api/threads")).status_code, 503)
          self.assertEqual(self.config_path.read_bytes(), original)
          self.save_configuration(configured)
          response = await client.get("/api/agents")
          self.assertEqual(response.status_code, 200, response.text)
          self.assertEqual(len(response.json()["data"]), 1)

  async def test_missing_memory_configuration_is_not_created(self):
    from shikigen.contracts.agents import AgentConfigurationUnavailable
    from shikigen.persistence.agent_store import AgentStore

    config = AppConfig(model=ModelConfig(), mcp=McpConfig())
    with self.assertRaises(AgentConfigurationUnavailable):
      await AgentStore(config).read_snapshot()
    self.assertIsNone(config.agent_library)

  async def test_deleted_agent_cannot_resume_pending_tool_or_write_side_effect(self):
    responses = [
      AIMessage(
        content="",
        tool_calls=[
          {
            "id": "pending-write",
            "name": "write_file",
            "args": {"path": "deleted.txt", "content": "must not execute"},
          }
        ],
      )
    ]
    async with self.client(responses) as client:
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      path = f"/api/threads/{thread_id}"
      frames = parse_sse_frames(
        (await client.post(path + "/stream", json={"message": "等待审批"})).text
      )
      run_id = frames[0]["data"]["run_id"]
      required = next(
        frame["data"]["payload"]
        for frame in frames
        if frame["event"] == "event" and frame["data"]["event_type"] == "required"
      )
      raw = self.read_configuration()
      raw["agent_library"]["agents"].append(
        {
          **raw["agent_library"]["agents"][0],
          "id": "deleted-agent",
          "name": "已删除助手",
          "is_builtin": False,
          "is_deleted": True,
        }
      )
      self.save_configuration(raw)
      with (
        closing(sqlite3.connect(self.config.storage.path)) as connection,
        connection,
      ):
        connection.execute(
          "UPDATE threads SET agent_id = 'deleted-agent' WHERE id = ?", (thread_id,)
        )
      run_path = path + f"/runs/{run_id}"
      original = (await client.get(run_path + "/events")).json()
      decisions = {
        interrupt["id"]: {"decisions": [{"type": "approve"}]}
        for interrupt in required["interrupts"]
      }
      result = await client.post(
        run_path + "/approval-decisions", json={"responses": decisions}
      )
      self.assertEqual(result.status_code, 409, result.text)
      events = (await client.get(run_path + "/events")).json()["data"]
      self.assertEqual(events[: len(original["data"])], original["data"])
      recovery_events = events[len(original["data"]) :]
      self.assertEqual(
        [(event["category"], event["event_type"]) for event in recovery_events],
        [
          ("message", "created"),
          ("approval", "invalidated"),
          ("lifecycle", "status_changed"),
        ],
      )
      tool_result, invalidation, status_change = recovery_events
      self.assertEqual(tool_result["payload"]["type"], "tool")
      self.assertEqual(tool_result["payload"]["tool_call_id"], "pending-write")
      self.assertEqual(tool_result["payload"]["status"], "error")
      self.assertEqual(invalidation["payload"]["reason"], "configuration_changed")
      self.assertEqual(status_change["payload"]["status"], "error")
      self.assertEqual(
        (await client.get(run_path)).json()["data"]["error_code"],
        "configuration_incompatible",
      )
      self.assertFalse((Path(self.directory.name) / "deleted.txt").exists())

  async def test_tool_saves_do_not_overwrite_agents_or_expand_literal_references(self):
    from shikigen.tools.tool_library import ToolLibrary, ToolLibraryError

    library = ToolLibrary(self.config_path)
    self.addAsyncCleanup(library.shutdown)
    payload = {
      "kind": "http",
      "name": "sample",
      "display_name": "Sample",
      "description": "sample",
      "method": "GET",
      "url": "https://example.com",
    }
    tool, stale_version = await library.save_tool(payload)
    raw = self.read_configuration()
    raw["agent_library"]["agents"][0]["description"] = "外部配置已更新"
    self.save_configuration(raw)
    async with self.client() as client:
      await client.get("/api/agents")
    with self.assertRaises(ToolLibraryError) as rejection:
      await library.save_tool(payload, tool_id=tool.id, version=stale_version)
    self.assertEqual(rejection.exception.code, "version_conflict")
    raw = self.read_configuration()
    raw["agent_library"]["agents"][0]["system_prompt"] = "$LITERAL_PROMPT"
    self.save_configuration(raw)
    _, version = await library.list_library_tools()
    await library.save_tool(payload, tool_id=tool.id, version=version)
    saved_configuration = self.read_configuration()
    self.assertEqual(saved_configuration["agent_library"], raw["agent_library"])
    self.assertEqual(len(saved_configuration["tool_library"]["tools"]), 1)
    loaded_library = load_app_config(self.config_path).agent_library
    assert loaded_library is not None
    self.assertEqual(loaded_library.agents[0].system_prompt, "$LITERAL_PROMPT")

  async def test_tool_previews_read_current_metadata_and_retain_stable_references(self):
    definition = {
      "kind": "http",
      "name": "search_fixture",
      "display_name": "搜索工具",
      "url": "https://example.com",
      "tags": [" 搜索 ", "mcp", "搜索"],
    }
    async with self.client() as client:
      created = await client.post("/api/tools", json=definition)
      self.assertEqual(created.status_code, 201, created.text)
      tool_id = created.json()["data"]["id"]
      reference = {"catalog": "tool_library", "id": tool_id, "name": "search_fixture"}
      raw = self.read_configuration()
      raw["agent_library"]["agents"][0]["tools"] = [reference]
      self.save_configuration(raw)
      agent_path = "/api/agents/builtin-assistant"
      initial = (await client.get(agent_path)).json()["data"]["tools"][0]
      self.assertEqual(initial["kind"], "http")
      self.assertEqual(initial["tags"], ["搜索", "mcp"])
      self.assertIsNone(initial["unavailable_reason"])

      saved_tool = (await client.get(f"/api/tools/{tool_id}")).json()
      renamed = {**definition, "name": "renamed_search", "tags": ["网页"]}
      response = await client.put(
        f"/api/tools/{tool_id}",
        json={"definition": renamed, "version": saved_tool["version"]},
      )
      self.assertEqual(response.status_code, 204, response.text)
      current = (await client.get(agent_path)).json()["data"]["tools"][0]
      self.assertEqual(current["id"], tool_id)
      self.assertEqual(current["name"], "renamed_search")
      self.assertEqual(current["tags"], ["网页"])
      self.assertEqual(
        self.read_configuration()["agent_library"]["agents"][0]["tools"], [reference]
      )

      saved_tool = (await client.get(f"/api/tools/{tool_id}")).json()
      disabled_definition = {**renamed, "enabled": False}
      del disabled_definition["tags"]
      response = await client.put(
        f"/api/tools/{tool_id}",
        json={"definition": disabled_definition, "version": saved_tool["version"]},
      )
      self.assertEqual(response.status_code, 204, response.text)
      disabled = (await client.get(agent_path)).json()["data"]["tools"][0]
      self.assertEqual(disabled["tags"], ["网页"])
      self.assertEqual(disabled["unavailable_reason"], "工具已停用")

      saved_tool = (await client.get(f"/api/tools/{tool_id}")).json()
      response = await client.put(
        f"/api/tools/{tool_id}",
        json={
          "definition": {**renamed, "enabled": False, "tags": []},
          "version": saved_tool["version"],
        },
      )
      self.assertEqual(response.status_code, 204, response.text)
      cleared = (await client.get(agent_path)).json()["data"]["tools"][0]
      self.assertEqual(cleared["tags"], [])
      self.assertEqual(cleared["unavailable_reason"], "工具已停用")

      saved_tool = (await client.get(f"/api/tools/{tool_id}")).json()
      response = await client.request(
        "DELETE", f"/api/tools/{tool_id}", json={"version": saved_tool["version"]}
      )
      self.assertEqual(response.status_code, 204, response.text)
      replacement = await client.post("/api/tools", json=renamed)
      self.assertEqual(replacement.status_code, 201, replacement.text)
      self.assertNotEqual(replacement.json()["data"]["id"], tool_id)
      missing = (await client.get(agent_path)).json()["data"]["tools"][0]
      self.assertEqual(missing["id"], tool_id)
      self.assertEqual(missing["name"], reference["name"])
      self.assertIsNone(missing["kind"])
      self.assertEqual(missing["tags"], [])
      self.assertEqual(missing["unavailable_reason"], "工具已删除")

      raw = self.read_configuration()
      raw["tool_library"]["tools"][0]["tags"] = [" "]
      self.save_configuration(raw)
      unavailable = await client.get(agent_path)
      self.assertEqual(unavailable.status_code, 200, unavailable.text)
      self.assertEqual(
        unavailable.json()["data"]["tools"][0]["unavailable_reason"],
        "工具库暂不可读，请重试",
      )

  async def test_legacy_runtime_mcp_reference_requires_tool_library_selection(self):
    raw = self.read_configuration()
    raw["agent_library"]["agents"][0]["tools"].append(
      {
        "catalog": "runtime",
        "id": "remote_search",
        "name": "remote_search",
      }
    )
    self.save_configuration(raw)
    async with self.client() as client:
      assistant = (await client.get("/api/agents")).json()["data"][0]
      remote_reference = next(
        tool for tool in assistant["tools"] if tool["name"] == "remote_search"
      )
      self.assertEqual(remote_reference["catalog"], "runtime")
      self.assertIsNone(remote_reference["kind"])
      self.assertIn("MCP 工具请从工具库选择", remote_reference["unavailable_reason"])
      raw = self.read_configuration()
      raw["agent_library"]["agents"][0]["tools"] = [
        {"source": "configured_mcp", "id": "remote_search", "name": "remote_search"}
      ]
      self.save_configuration(raw)
      current = (await client.get("/api/agents")).json()["data"][0]["tools"][0]
      self.assertEqual(current["catalog"], "runtime")
      self.assertIsNone(current["kind"])
      self.assertIn("MCP 工具请从工具库选择", current["unavailable_reason"])
      self.assertNotIn("source", current)
