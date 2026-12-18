"""第03票：草稿保存、复制与会话归属的公开 API 验收。"""

import asyncio
from unittest.mock import patch
from uuid import UUID, uuid4

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from runtime_fixtures import ToolModel
from sse_fixtures import parse_sse_frames


class AgentCreationApiTests(AgentApiFixture):
  async def create_saved_agent(self, client, **configuration):
    snapshot = (await client.get("/api/agents/builtin-assistant")).json()
    response = await client.post(
      "/api/agents",
      json={
        "configuration": {"name": "自建助手", **configuration},
        "version": snapshot["version"],
      },
    )
    self.assertEqual(response.status_code, 200, response.text)
    agent_id = response.json()["agent_id"]
    return (await client.get(f"/api/agents/{agent_id}")).json()["configuration"]

  async def test_create_and_copy_preserve_default_and_saved_source(self):
    legacy_config = self.read_configuration()
    legacy_config["agent_library"]["agents"][0].pop("auto_compaction_enabled", None)
    self.save_configuration(legacy_config)
    async with self.client() as client:
      source = (await client.get("/api/agents/builtin-assistant")).json()
      self.assertIs(source["configuration"]["auto_compaction_enabled"], True)
      source = await self.update_agent(client, auto_compaction_enabled=False)
      self.assertIs(source["configuration"]["auto_compaction_enabled"], False)
      response = await client.post(
        "/api/agents",
        json={
          "configuration": {"name": "翻译助手", "system_prompt": "只做翻译"},
          "version": source["version"],
        },
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(set(response.json()), {"agent_id"})
      agent_id = response.json()["agent_id"]
      created_snapshot = (await client.get(f"/api/agents/{agent_id}")).json()
      created_configuration = created_snapshot["configuration"]
      self.assertEqual(UUID(agent_id).version, 4)
      self.assertFalse(created_configuration["is_builtin"])
      self.assertFalse(created_configuration["delegation_enabled"])
      self.assertIs(created_configuration["auto_compaction_enabled"], True)
      self.assertEqual(created_configuration["tools"], [])
      response = await client.post(
        "/api/agents",
        json={
          "source_agent_id": "builtin-assistant",
          "configuration": {"name": "内置助手 副本"},
          "version": created_snapshot["version"],
        },
      )
      self.assertEqual(response.status_code, 200, response.text)
      copied_id = response.json()["agent_id"]
      copied_configuration = (await client.get(f"/api/agents/{copied_id}")).json()[
        "configuration"
      ]
      self.assertEqual(UUID(copied_configuration["id"]).version, 4)
      self.assertNotEqual(copied_configuration["id"], agent_id)
      self.assertEqual(copied_configuration["tools"], source["configuration"]["tools"])
      self.assertTrue(copied_configuration["delegation_enabled"])
      self.assertIs(copied_configuration["auto_compaction_enabled"], False)
      self.assertFalse(copied_configuration["is_builtin"])
      self.assertNotEqual(copied_configuration["id"], source["configuration"]["id"])
      catalog = (await client.get("/api/agents")).json()
      self.assertEqual(catalog["default_agent_id"], "builtin-assistant")
      self.assertEqual(len(catalog["data"]), 3)
      self.assertEqual(
        {agent["id"]: agent["auto_compaction_enabled"] for agent in catalog["data"]},
        {"builtin-assistant": False, agent_id: True, copied_id: False},
      )
      self.assertEqual(
        (await client.get(f"/api/agents/{agent_id}")).json()["configuration"],
        created_configuration,
      )

  async def test_selected_agents_keep_ownership_and_execute_without_tools(self):
    captures, bindings = [], []

    class RecordingModel(ToolModel):
      def bind_tools(self, tools, **kwargs):
        bindings.extend(tool.name for tool in tools)
        return self

      async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        captures.append(messages)
        return ChatResult(
          generations=[ChatGeneration(message=AIMessage(content="完成"))]
        )

    async with self.client() as client:
      first = await self.create_saved_agent(
        client, system_prompt="只做翻译", model_name="translation"
      )
      second = await self.create_saved_agent(
        client, name="审阅助手", system_prompt="只做审阅", model_name="review"
      )
      threads = []
      for agent in (first, second):
        response = await client.post("/api/threads", json={"agent_id": agent["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        threads.append(response.json()["thread_id"])
      blank_threads = (await client.get("/api/threads?limit=20")).json()["data"]
      self.assertEqual(
        {thread["id"]: thread["agent_id"] for thread in blank_threads},
        {threads[0]: first["id"], threads[1]: second["id"]},
      )
      with patch(
        "shikigen.core.agent.create_chat_model",
        return_value=RecordingModel(responses=[AIMessage(content="unused")]),
      ) as create_model:
        for thread, model_name, prompt in (
          (threads[0], "translation", "只做翻译"),
          (threads[1], "review", "只做审阅"),
          (threads[0], "translation", "只做翻译"),
        ):
          response = await client.post(
            f"/api/threads/{thread}/stream", json={"message": "开始"}
          )
          self.assertEqual(
            parse_sse_frames(response.text)[-1]["data"]["status"],
            "completed",
            response.text,
          )
          self.assertEqual(create_model.call_args.args[0].default, model_name)
          self.assertEqual(
            [message.content for message in captures[-1] if message.type == "system"],
            [prompt],
          )
      self.assertEqual(bindings, [])
      page = (await client.get("/api/threads?limit=20")).json()["data"]
      self.assertEqual(
        {thread["id"]: thread["agent_id"] for thread in page},
        {threads[0]: first["id"], threads[1]: second["id"]},
      )
      thread_path = f"/api/threads/{threads[0]}"
      response = await client.patch(thread_path, json={"agent_id": second["id"]})
      self.assertEqual(response.status_code, 405, response.text)
      self.assertEqual(
        (await client.get(thread_path)).json()["data"]["agent_id"], first["id"]
      )

  async def test_conflicts_reject_stale_creation_without_side_effects(
    self,
  ):
    async with self.client() as client:
      version = (await client.get("/api/agents/builtin-assistant")).json()["version"]
      request = {
        "configuration": {"name": "唯一助手"},
        "version": version,
      }
      responses = await asyncio.gather(
        client.post("/api/agents", json=request),
        client.post("/api/agents", json=request),
      )
      self.assertEqual(
        sorted(response.status_code for response in responses), [200, 409]
      )
      accepted_response = next(
        response.json() for response in responses if response.status_code == 200
      )
      created_id = accepted_response["agent_id"]
      saved_snapshot = (await client.get(f"/api/agents/{created_id}")).json()
      self.assertEqual(
        (await client.get(f"/api/agents/{created_id}")).json()["configuration"]["name"],
        "唯一助手",
      )
      stale_creation = await client.post("/api/agents", json=request)
      self.assertEqual(stale_creation.status_code, 409, stale_creation.text)
      self.assertEqual(len((await client.get("/api/agents")).json()["data"]), 2)
      unavailable_source = await client.post(
        "/api/agents",
        json={
          **request,
          "version": saved_snapshot["version"],
          "source_agent_id": "missing",
        },
      )
      self.assertEqual(unavailable_source.status_code, 404)
      self.assertEqual(len((await client.get("/api/agents")).json()["data"]), 2)
      for changes in (
        {"id": "builtin-assistant"},
        {"id": str(uuid4())},
        {"configuration": {"name": "   "}},
        {"configuration": {"name": "越权", "is_builtin": True}},
      ):
        response = await client.post("/api/agents", json={**request, **changes})
        self.assertEqual(response.status_code, 422, response.text)

  async def test_server_generated_identity_survives_edit_copy_and_restart(self):
    async with self.client() as client:
      configuration = await self.create_saved_agent(client, name="后端创建的助手")
      self.assertEqual(UUID(configuration["id"]).version, 4)
      self.assertNotIn("creation_request_id", configuration)
    async with self.client() as client:
      detail = await client.get(f"/api/agents/{configuration['id']}")
      self.assertEqual(detail.status_code, 200, detail.text)
      self.assertEqual(detail.json()["configuration"], configuration)
      configuration_update = await self.update_agent(
        client, agent_id=configuration["id"], name="更新后的助手"
      )
      copy_response = await client.post(
        "/api/agents",
        json={
          "source_agent_id": configuration["id"],
          "configuration": {"name": "自建助手 副本"},
          "version": configuration_update["version"],
        },
      )
      self.assertEqual(copy_response.status_code, 200, copy_response.text)
      copied_id = copy_response.json()["agent_id"]
      self.assertNotEqual(copied_id, configuration["id"])
      self.assertEqual(UUID(copied_id).version, 4)
      for expected_id, expected_name in (
        (configuration["id"], "更新后的助手"),
        (copied_id, "自建助手 副本"),
      ):
        result = await client.get(f"/api/agents/{expected_id}")
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["configuration"]["id"], expected_id)
        self.assertEqual(result.json()["configuration"]["name"], expected_name)

  async def test_restart_preserves_ownership_and_rejects_invalid_selection(
    self,
  ):
    async with self.client() as client:
      agent = await self.create_saved_agent(client, name="持久助手")
      thread_id = (
        await client.post("/api/threads", json={"agent_id": agent["id"]})
      ).json()["thread_id"]
      for agent_id in ("missing", "", " "):
        response = await client.post("/api/threads", json={"agent_id": agent_id})
        self.assertIn(response.status_code, (409, 422))
      self.assertEqual(
        len((await client.get("/api/threads?limit=20")).json()["data"]), 1
      )
    async with self.client() as client:
      self.assertEqual(
        (await client.get(f"/api/agents/{agent['id']}")).json()["configuration"][
          "name"
        ],
        "持久助手",
      )
      thread = (await client.get("/api/threads?limit=20")).json()["data"][0]
      self.assertEqual((thread["id"], thread["agent_id"]), (thread_id, agent["id"]))
      original = self.read_configuration()
      original["agent_library"]["default_agent_id"] = agent["id"]
      self.save_configuration(original)
      default_id = (await client.post("/api/threads")).json()["thread_id"]
      page = (await client.get("/api/threads?limit=20")).json()["data"]
      self.assertEqual(
        next(thread for thread in page if thread["id"] == default_id)["agent_id"],
        agent["id"],
      )
      original["agent_library"]["default_agent_id"] = None
      original["agent_library"]["agents"][-1]["is_enabled"] = False
      self.save_configuration(original)
      self.assertEqual(
        (await client.post("/api/threads", json={"agent_id": agent["id"]})).status_code,
        409,
      )
      self.assertEqual((await client.post("/api/threads")).status_code, 409)
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "拒绝新运行"}
      )
      self.assertEqual(response.status_code, 409, response.text)
