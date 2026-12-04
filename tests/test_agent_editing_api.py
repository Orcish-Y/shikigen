"""第02票：公开 API 验证配置编辑与单阶段执行边界。"""

import asyncio
from pathlib import Path
from unittest.mock import patch

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from runtime_fixtures import ToolModel
from shikigen.persistence.chat_store import open_chat_store
from sse_fixtures import parse_sse_frames


class AgentEditingApiTests(AgentApiFixture):
  async def test_saved_prompt_and_model_apply_to_new_runs_without_save_side_effects(
    self,
  ):
    captures = []

    class RecordingModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        captures.append(messages)
        return ChatResult(
          generations=[
            ChatGeneration(message=AIMessage(content=f"回答{len(captures)}"))
          ]
        )

    async with self.client() as client:
      thread = (await client.post("/api/threads")).json()["thread_id"]
      path = f"/api/threads/{thread}/stream"
      for prompt, model_name in (
        ("新系统指令", "override-model"),
        (None, None),
        ("", None),
        (" \n ", None),
      ):
        with patch(
          "shikigen.core.agent.create_chat_model",
          return_value=RecordingModel(responses=[AIMessage(content="unused")]),
        ) as create_model:
          result = await self.update_agent(
            client, name="已编辑助手", system_prompt=prompt, model_name=model_name
          )
          create_model.assert_not_called()
          self.assertEqual(result["configuration"]["system_prompt"], prompt)
          self.assertTrue(result["configuration"]["is_builtin"])
          self.assertTrue(result["configuration"]["delegation_enabled"])
          response = await client.post(path, json={"message": "使用最新配置"})
          self.assertEqual(response.status_code, 200, response.text)
          self.assertEqual(
            parse_sse_frames(response.text)[-1]["data"]["status"],
            "completed",
            response.text,
          )
          self.assertEqual(
            create_model.call_args.args[0].default, model_name or "fixture-model"
          )
        self.assertEqual(
          [message.content for message in captures[-1] if message.type == "system"],
          [prompt] if prompt and prompt.strip() else [],
        )
      self.assertEqual(
        (await client.get("/api/agents")).json()["data"][0]["name"], "已编辑助手"
      )

  async def test_saving_during_execution_changes_only_the_next_phase(self):
    entered, release = asyncio.Event(), asyncio.Event()
    captures = []

    class BlockingModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        captures.append(messages)
        if len(captures) == 1:
          entered.set()
          await release.wait()
        return ChatResult(
          generations=[
            ChatGeneration(message=AIMessage(content=f"阶段{len(captures)}"))
          ]
        )

    async with self.client() as client:
      await self.update_agent(client, system_prompt="阶段一", model_name="model-one")
      thread = (await client.post("/api/threads")).json()["thread_id"]
      with patch(
        "shikigen.core.agent.create_chat_model",
        return_value=BlockingModel(responses=[AIMessage(content="unused")]),
      ) as create_model:
        request = asyncio.create_task(
          client.post(f"/api/threads/{thread}/stream", json={"message": "第一阶段"})
        )
        try:
          await asyncio.wait_for(entered.wait(), 10)
          await self.update_agent(
            client, system_prompt="阶段二", model_name="model-two"
          )
          self.assertEqual(create_model.call_args.args[0].default, "model-one")
        finally:
          release.set()
        self.assertEqual(
          parse_sse_frames((await request).text)[-1]["data"]["status"], "completed"
        )
        response = await client.post(
          f"/api/threads/{thread}/stream", json={"message": "第二阶段"}
        )
        self.assertEqual(
          parse_sse_frames(response.text)[-1]["data"]["status"],
          "completed",
          response.text,
        )
        self.assertEqual(create_model.call_args.args[0].default, "model-two")
      self.assertEqual(
        [
          [message.content for message in messages if message.type == "system"]
          for messages in captures
        ],
        [["阶段一"], ["阶段二"]],
      )

  async def test_existing_approval_uses_latest_configuration_and_original_action(self):
    captures = []
    filename = Path(self.directory.name) / "approved.txt"

    class ApprovalModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        captures.append(messages)
        if messages[-1].content == "对照新运行":
          reply = AIMessage(content="新会话使用新配置")
        elif messages[-1].type == "human":
          reply = AIMessage(
            content="",
            tool_calls=[
              {
                "id": "approval-write",
                "name": "write_file",
                "args": {"path": str(filename), "content": "approved"},
              }
            ],
          )
        else:
          reply = AIMessage(content="审批后完成")
        return ChatResult(generations=[ChatGeneration(message=reply)])

    async with self.client() as client:
      await self.update_agent(
        client, system_prompt="原阶段指令", model_name="original-model"
      )
      thread = (await client.post("/api/threads")).json()["thread_id"]
      with patch(
        "shikigen.core.agent.create_chat_model",
        return_value=ApprovalModel(responses=[AIMessage(content="unused")]),
      ) as create_model:
        frames = parse_sse_frames(
          (
            await client.post(f"/api/threads/{thread}/stream", json={"message": "写入"})
          ).text
        )
        self.assertEqual(frames[-1]["data"]["status"], "interrupted")
        self.assertEqual(create_model.call_args.args[0].default, "original-model")
        self.assertFalse(filename.exists())
        run_id = frames[0]["data"]["run_id"]
        required = next(
          frame["data"]["payload"]
          for frame in frames
          if frame["event"] == "event" and frame["data"]["event_type"] == "required"
        )
        await self.update_agent(
          client, system_prompt="恢复后的新指令", model_name="next-model"
        )
        other_thread_id = (await client.post("/api/threads")).json()["thread_id"]
        other_response = await client.post(
          f"/api/threads/{other_thread_id}/stream", json={"message": "对照新运行"}
        )
        self.assertEqual(
          parse_sse_frames(other_response.text)[-1]["data"]["status"],
          "completed",
          other_response.text,
        )
        self.assertEqual(
          [message.content for message in captures[-1] if message.type == "system"],
          ["恢复后的新指令"],
        )
        raw_configuration = self.read_configuration()
        raw_configuration["agent_library"]["default_agent_id"] = None
        raw_configuration["agent_library"]["agents"][0]["is_enabled"] = False
        self.save_configuration(raw_configuration)
        self.assertEqual(
          (await client.get("/api/agents/builtin-assistant")).status_code, 200
        )
        approval_decisions = {
          "responses": {
            interrupt["id"]: {"decisions": [{"type": "approve"}]}
            for interrupt in required["interrupts"]
          }
        }
        approval_url = f"/api/threads/{thread}/runs/{run_id}/approval-decisions"
        disabled_response = await client.post(approval_url, json=approval_decisions)
        self.assertEqual(disabled_response.status_code, 409, disabled_response.text)
        self.assertFalse(filename.exists())
        raw_configuration["agent_library"]["agents"][0]["is_enabled"] = True
        self.save_configuration(raw_configuration)
        resumed = await client.post(approval_url, json=approval_decisions)
        self.assertEqual(create_model.call_args.args[0].default, "next-model")
      self.assertEqual(resumed.status_code, 200, resumed.text)
      resumed_frames = parse_sse_frames(resumed.text)
      self.assertEqual(resumed_frames[0]["data"]["run_id"], run_id)
      self.assertEqual(resumed_frames[-1]["data"]["status"], "completed", resumed.text)
      self.assertEqual(filename.read_text(), "approved")
      self.assertEqual(
        [
          [message.content for message in messages if message.type == "system"]
          for messages in captures
        ],
        [["原阶段指令"], ["恢复后的新指令"], ["恢复后的新指令"]],
      )
      self.assertEqual(
        [
          (call["id"], call["name"], call["args"])
          for message in captures[-1]
          if message.type == "ai"
          for call in message.tool_calls
        ],
        [
          (
            "approval-write",
            "write_file",
            {"path": str(filename), "content": "approved"},
          )
        ],
      )
      facts = (
        await client.get(f"/api/threads/{thread}/runs/{run_id}/messages")
      ).json()["data"]
      self.assertEqual(sum(fact["content"]["type"] == "tool" for fact in facts), 1)

  async def test_cancelled_run_can_start_again_with_latest_configuration(self):
    model_entered_event = asyncio.Event()
    release_model_event = asyncio.Event()
    captures = []

    class BlockingModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        captures.append(messages)
        model_entered_event.set()
        await release_model_event.wait()
        return ChatResult(
          generations=[ChatGeneration(message=AIMessage(content="完成"))]
        )

    async with self.client() as client:
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      stream_path = f"/api/threads/{thread_id}/stream"
      with patch(
        "shikigen.core.agent.create_chat_model",
        return_value=BlockingModel(responses=[]),
      ):
        request_task = asyncio.create_task(
          client.post(stream_path, json={"message": "等待"})
        )
        try:
          await asyncio.wait_for(model_entered_event.wait(), 10)
          thread_page = await client.get("/api/threads?limit=20")
          self.assertEqual(thread_page.status_code, 200, thread_page.text)
          threads = thread_page.json()["data"]
          run_id = next(
            thread["run_id"] for thread in threads if thread["id"] == thread_id
          )
          cancellation = await client.post(
            f"/api/threads/{thread_id}/runs/{run_id}/cancel"
          )
          self.assertEqual(cancellation.status_code, 200, cancellation.text)
          self.assertEqual(cancellation.json()["data"]["status"], "cancelled")
        finally:
          release_model_event.set()
        cancelled = await asyncio.wait_for(request_task, 10)
        self.assertEqual(
          parse_sse_frames(cancelled.text)[-1]["data"]["status"], "cancelled"
        )
        await self.update_agent(client, system_prompt="取消后的新指令")
        response = await client.post(stream_path, json={"message": "再次运行"})
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      self.assertEqual(
        [message.content for message in captures[-1] if message.type == "system"],
        ["取消后的新指令"],
      )

  async def test_restart_resolves_pending_approval_by_owned_agent(self):
    configuration = self.read_configuration()
    library = configuration["agent_library"]
    library["agents"].append(
      {
        **library["agents"][0],
        "id": "owned-agent",
        "name": "归属助手",
        "is_builtin": False,
        "system_prompt": "只属于此会话的恢复指令",
        "model_name": "owned-model",
      }
    )
    self.save_configuration(configuration)
    # 第02票仍由内置智能体创建新会话；种入已有归属，验证恢复不误用默认智能体。
    thread_id = "owned-thread"
    async with open_chat_store(Path(self.config.storage.path)) as store:
      await store.create_thread(thread_id, agent_id="owned-agent")
    captures = []
    filename = Path(self.directory.name) / "restart-approved.txt"

    class RestartModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        captures.append(messages)
        reply = AIMessage(content="恢复完成")
        if messages[-1].type == "human":
          reply = AIMessage(
            content="",
            tool_calls=[
              {
                "id": "restart-write",
                "name": "write_file",
                "args": {"path": str(filename), "content": "restored"},
              }
            ],
          )
        return ChatResult(generations=[ChatGeneration(message=reply)])

    async with self.client(model=RestartModel(responses=[])) as client:
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "等待重启后批准"}
      )
      frames = parse_sse_frames(response.text)
      self.assertEqual(frames[-1]["data"]["status"], "interrupted", response.text)
      run_id = frames[0]["data"]["run_id"]
      required = next(
        frame["data"]["payload"]
        for frame in frames
        if frame["event"] == "event" and frame["data"]["event_type"] == "required"
      )
      self.assertFalse(filename.exists())
      await self.update_agent(
        client,
        agent_id="owned-agent",
        system_prompt="重启后的新指令",
        model_name="restarted-model",
      )

    async with self.client(model=RestartModel(responses=[])) as client:
      thread_page = (await client.get("/api/threads?limit=20")).json()
      self.assertEqual(thread_page["data"][0]["agent_id"], "owned-agent")
      response = await client.post(
        f"/api/threads/{thread_id}/runs/{run_id}/approval-decisions",
        json={
          "responses": {
            interrupt["id"]: {"decisions": [{"type": "approve"}]}
            for interrupt in required["interrupts"]
          }
        },
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      facts = (
        await client.get(f"/api/threads/{thread_id}/runs/{run_id}/messages")
      ).json()["data"]
      self.assertEqual(sum(fact["content"]["type"] == "tool" for fact in facts), 1)
    self.assertEqual(filename.read_text(encoding="utf-8"), "restored")
    self.assertEqual(
      [
        [message.content for message in messages if message.type == "system"]
        for messages in captures
      ],
      [["只属于此会话的恢复指令"], ["重启后的新指令"]],
    )

  async def test_invalid_fields_and_stale_version_preserve_file_and_other_groups(self):
    async with self.client() as client:
      raw = self.read_configuration()
      raw["model"]["api_key"] = "${KEEP_LITERAL}"
      self.save_configuration(raw)
      original = self.config_path.read_bytes()
      configuration_snapshot = (
        await client.get("/api/agents/builtin-assistant")
      ).json()
      draft = {
        field: configuration_snapshot["configuration"][field]
        for field in ("name", "icon", "description", "system_prompt", "model_name")
      }
      for changes, expected_status in (
        ({"name": "  "}, 422),
        ({"model_name": " "}, 422),
        ({"is_builtin": False}, 422),
        ({"is_enabled": False}, 409),
      ):
        response = await client.put(
          "/api/agents/builtin-assistant",
          json={
            "configuration": {**draft, **changes},
            "version": configuration_snapshot["version"],
          },
        )
        self.assertEqual(response.status_code, expected_status, response.text)
        self.assertEqual(self.config_path.read_bytes(), original)
      await self.update_agent(client, description="已保存说明")
      response = await client.put(
        "/api/agents/builtin-assistant",
        json={"configuration": draft, "version": configuration_snapshot["version"]},
      )
      self.assertEqual(response.status_code, 409, response.text)
      self.assertEqual(self.read_configuration()["model"]["api_key"], "${KEEP_LITERAL}")

  async def test_tool_and_agent_writes_preserve_each_others_configuration(self):
    async with self.client() as client:
      tool_draft = {
        "kind": "python",
        "name": "race_tool",
        "display_name": "并发工具",
        "source": "def main(): return 1\n",
      }
      created = await client.post("/api/tools", json=tool_draft)
      self.assertEqual(created.status_code, 201, created.text)
      tool_id = created.json()["data"]["id"]
      tool_read = (await client.get(f"/api/tools/{tool_id}")).json()
      agent_read = (await client.get("/api/agents/builtin-assistant")).json()
      agent_draft = {
        key: value
        for key, value in agent_read["configuration"].items()
        if key in {"name", "icon", "description", "system_prompt", "model_name"}
      }
      agent_draft["description"] = "并发保存的智能体说明"
      tool_draft["display_name"] = "并发保存的工具名称"
      agent_response, tool_response = await asyncio.gather(
        client.put(
          "/api/agents/builtin-assistant",
          json={"configuration": agent_draft, "version": agent_read["version"]},
        ),
        client.put(
          f"/api/tools/{tool_id}",
          json={"definition": tool_draft, "version": tool_read["version"]},
        ),
      )
      self.assertIn(agent_response.status_code, (200, 409), agent_response.text)
      self.assertIn(tool_response.status_code, (204, 409), tool_response.text)
      self.assertTrue(
        agent_response.status_code == 200 or tool_response.status_code == 204
      )
      latest_agent = (await client.get("/api/agents/builtin-assistant")).json()[
        "configuration"
      ]
      latest_tool = (await client.get(f"/api/tools/{tool_id}")).json()["data"]
      self.assertEqual(
        latest_agent["description"],
        agent_draft["description"]
        if agent_response.status_code == 200
        else agent_read["configuration"]["description"],
      )
      self.assertEqual(
        latest_tool["display_name"],
        tool_draft["display_name"]
        if tool_response.status_code == 204
        else tool_read["data"]["display_name"],
      )
      self.assertIn("model", self.read_configuration())

  async def test_non_object_configuration_returns_unavailable_without_writing(self):
    async with self.client() as client:
      configuration_snapshot = (
        await client.get("/api/agents/builtin-assistant")
      ).json()
      draft = {
        field: configuration_snapshot["configuration"][field]
        for field in ("name", "icon", "description", "system_prompt", "model_name")
      }
      thread = (await client.post("/api/threads")).json()["thread_id"]
      original = self.config_path.read_bytes()
      try:
        for invalid_configuration in ([], None, "invalid configuration"):
          with self.subTest(configuration=invalid_configuration):
            self.save_configuration(invalid_configuration)
            invalid_content = self.config_path.read_bytes()
            responses = [
              await client.get("/api/agents"),
              await client.get("/api/agents/builtin-assistant"),
              await client.put(
                "/api/agents/builtin-assistant",
                json={
                  "configuration": draft,
                  "version": configuration_snapshot["version"],
                },
              ),
              await client.post(
                f"/api/threads/{thread}/stream", json={"message": "不可用时拒绝新运行"}
              ),
            ]
            for response in responses:
              self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(self.config_path.read_bytes(), invalid_content)
      finally:
        self.config_path.write_bytes(original)
