"""第05票：通过公开配置与运行入口验证工具选择及稳定身份。"""

import asyncio
import json
import sys
from pathlib import Path

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage
from runtime_fixtures import ToolModel
from sse_fixtures import parse_sse_frames


class AgentToolSelectionApiTests(AgentApiFixture):
  async def test_mixed_tool_sources_keep_their_identities_and_arguments(self):
    responses = [
      AIMessage(
        content="",
        tool_calls=[
          {"id": "beta-call", "name": "library_beta", "args": {"amount": 4}},
          {"id": "sum-call", "name": "add", "args": {"a": 2, "b": 3}},
          {"id": "alpha-call", "name": "library_alpha", "args": {"value": 6}},
        ],
      ),
      AIMessage(content="混合工具完成"),
    ]
    async with self.client(responses) as client:
      tool_ids = {}
      for name, source in (
        ("library_alpha", "def main(value: int):\n    return value + 10\n"),
        ("library_beta", "def main(amount: int):\n    return amount * 3\n"),
      ):
        response = await client.post(
          "/api/tools",
          json={"kind": "python", "name": name, "display_name": name, "source": source},
        )
        self.assertEqual(response.status_code, 201, response.text)
        tool_ids[name] = response.json()["data"]["id"]
      await self.update_agent(
        client,
        tools=[
          {
            "catalog": "tool_library",
            "id": tool_ids["library_beta"],
            "name": "library_beta",
          },
          {"catalog": "runtime", "id": "add", "name": "add"},
          {
            "catalog": "tool_library",
            "id": tool_ids["library_alpha"],
            "name": "library_alpha",
          },
        ],
      )
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "使用混合工具"}
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      messages = (await client.get(f"/api/threads/{thread_id}/messages")).json()["data"]
      results = {
        message["content"]["tool_call_id"]: message["content"]
        for message in messages
        if message["content"]["type"] == "tool"
      }
      self.assertEqual(set(results), {"beta-call", "sum-call", "alpha-call"})
      self.assertEqual(json.loads(results["beta-call"]["content"])["data"], 12)
      self.assertEqual(results["sum-call"]["content"], "5.0")
      self.assertEqual(json.loads(results["alpha-call"]["content"])["data"], 16)

  async def test_saving_tool_selection_does_not_change_an_active_phase(self):
    model_entry = asyncio.Event()
    model_release = asyncio.Event()
    offered_tools = []
    generation_count = 0

    class BlockingModel(ToolModel):
      def bind_tools(self, tools, **kwargs):
        offered_tools.append({tool.name for tool in tools} - {"task"})
        return self

      async def _agenerate(self, messages, **kwargs):
        nonlocal generation_count
        generation_count += 1
        if generation_count == 1:
          model_entry.set()
          await model_release.wait()
        return await super()._agenerate(messages, **kwargs)

    model = BlockingModel(
      responses=[
        AIMessage(
          content="",
          tool_calls=[{"id": "active-add", "name": "add", "args": {"a": 3, "b": 4}}],
        ),
        AIMessage(content="旧阶段完成"),
        AIMessage(content="新阶段纯聊天"),
      ]
    )
    async with self.client(model=model) as client:
      await self.update_agent(
        client, tools=[{"catalog": "runtime", "id": "add", "name": "add"}]
      )
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      path = f"/api/threads/{thread_id}/stream"
      request = asyncio.create_task(client.post(path, json={"message": "先计算"}))
      try:
        await asyncio.wait_for(model_entry.wait(), 10)
        await self.update_agent(client, tools=[])
      finally:
        model_release.set()
      response = await request
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      self.assertTrue(all(names == {"add"} for names in offered_tools))
      count = len(offered_tools)
      response = await client.post(path, json={"message": "再聊天"})
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      self.assertTrue(all(not names for names in offered_tools[count:]))
      messages = (await client.get(f"/api/threads/{thread_id}/messages")).json()["data"]
      result = next(
        message["content"]
        for message in messages
        if message["content"]["type"] == "tool"
      )
      self.assertEqual(result["content"], "7.0")

  async def test_selected_mcp_uses_only_imported_library_identity(self):
    async with self.client(
      [
        AIMessage(
          content="",
          tool_calls=[
            {
              "id": "remote-action",
              "name": "selected_search",
              "args": {"query": "stable-query"},
            }
          ],
        ),
        AIMessage(content="远程完成"),
      ]
    ) as client:
      creation_response = await client.post(
        "/api/mcp/connections",
        json={
          "display_name": "选用的连接",
          "command": sys.executable,
          "args": [str(Path(__file__).parent / "fixtures/mcp_stdio_server.py")],
          "env": {"SECRET_MARKER": "not-in-tool-catalog"},
        },
      )
      self.assertEqual(creation_response.status_code, 201, creation_response.text)
      connection_id = creation_response.json()["data"]["id"]
      discovery_response = await client.post(
        f"/api/mcp/connections/{connection_id}/discover"
      )
      self.assertEqual(discovery_response.status_code, 200, discovery_response.text)
      import_response = await client.post(
        f"/api/mcp/connections/{connection_id}/imports",
        json={
          "discovery_id": discovery_response.json()["data"]["discovery_id"],
          "tools": [{"remote_name": "search", "name": "selected_search"}],
        },
      )
      self.assertEqual(import_response.status_code, 200, import_response.text)
      tool_id = import_response.json()["data"][0]["id"]
      options = await client.get("/api/tools")
      mcp_options = [tool for tool in options.json()["data"] if tool["kind"] == "mcp"]
      self.assertEqual(len(mcp_options), 1)
      self.assertEqual(mcp_options[0]["catalog"], "tool_library")
      self.assertEqual(mcp_options[0]["connection_id"], connection_id)
      self.assertEqual(mcp_options[0]["remote_name"], "search")
      self.assertNotIn("not-in-tool-catalog", options.text)
      await self.update_agent(
        client,
        tools=[{"catalog": "tool_library", "id": tool_id, "name": "selected_search"}],
      )
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "远程查询"}
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      messages = (await client.get(f"/api/threads/{thread_id}/messages")).json()["data"]
      result = next(
        message["content"]
        for message in messages
        if message["content"]["type"] == "tool"
      )
      self.assertIn("stable-query", result["content"])
      configuration = self.read_configuration()
      configuration["tool_library"]["mcp_connections"] = {}
      self.save_configuration(configuration)
      detail = (await client.get("/api/agents/builtin-assistant")).json()
      self.assertEqual(detail["configuration"]["tools"][0]["id"], tool_id)
      self.assertIn("MCP connection", detail["data"]["tools"][0]["unavailable_reason"])

  async def test_selected_http_uses_existing_execution_contract(self):
    requests = []

    async def serve(reader, writer):
      requests.append(await reader.readuntil(b"\r\n\r\n"))
      body = b'{"answer":41}'
      writer.write(
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
        b"Content-Length: 13\r\nConnection: close\r\n\r\n" + body
      )
      await writer.drain()
      writer.close()
      await writer.wait_closed()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    self.addAsyncCleanup(server.wait_closed)
    self.addCleanup(server.close)
    async with self.client(
      [
        AIMessage(
          content="",
          tool_calls=[{"id": "http-action", "name": "selected_http", "args": {}}],
        ),
        AIMessage(content="HTTP完成"),
      ]
    ) as client:
      response = await client.post(
        "/api/tools",
        json={
          "kind": "http",
          "name": "selected_http",
          "display_name": "HTTP查询",
          "url": f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/result",
        },
      )
      self.assertEqual(response.status_code, 201, response.text)
      tool_id = response.json()["data"]["id"]
      await self.update_agent(
        client,
        tools=[{"catalog": "tool_library", "id": tool_id, "name": "selected_http"}],
      )
      self.assertEqual(requests, [], "保存和读取配置不能发送业务请求")
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "读取HTTP"}
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      self.assertEqual(len(requests), 1)
      self.assertTrue(requests[0].startswith(b"GET /result HTTP/1.1"))
      messages = (await client.get(f"/api/threads/{thread_id}/messages")).json()["data"]
      result = next(
        message["content"]
        for message in messages
        if message["content"]["type"] == "tool"
      )
      self.assertIn("41", result["content"])

  async def test_selected_write_approval_survives_restart_and_rejection_has_no_effect(
    self,
  ):
    for decision in ("approve", "reject"):
      with self.subTest(decision=decision):
        target = Path(self.directory.name) / f"{decision}-selected.txt"
        async with self.client(
          [
            AIMessage(
              content="",
              tool_calls=[
                {
                  "id": "original-write",
                  "name": "write_file",
                  "args": {"path": str(target), "content": "original arguments"},
                }
              ],
            )
          ]
        ) as client:
          await self.update_agent(
            client,
            tools=[{"catalog": "runtime", "id": "write_file", "name": "write_file"}],
          )
          thread_id = (await client.post("/api/threads")).json()["thread_id"]
          response = await client.post(
            f"/api/threads/{thread_id}/stream", json={"message": "写文件"}
          )
          frames = parse_sse_frames(response.text)
          self.assertEqual(frames[-1]["data"]["status"], "interrupted", response.text)
          run_id = frames[0]["data"]["run_id"]
          path = f"/api/threads/{thread_id}/runs/{run_id}"
          events = (await client.get(path + "/events")).json()["data"]
          approval = next(
            event["payload"] for event in events if event["event_type"] == "required"
          )
          self.assertFalse(target.exists())
        async with self.client([AIMessage(content="审批后完成")]) as client:
          history = (await client.get(path + "/events")).json()["data"]
          self.assertEqual(
            next(
              event["payload"] for event in history if event["event_type"] == "required"
            ),
            approval,
          )
          response = await client.post(
            path + "/approval-decisions",
            json={
              "responses": {
                pending["id"]: {"decisions": [{"type": decision}]}
                for pending in approval["interrupts"]
              }
            },
          )
          self.assertEqual(response.status_code, 200, response.text)
          self.assertEqual(
            parse_sse_frames(response.text)[-1]["data"]["status"],
            "completed",
            response.text,
          )
          if decision == "approve":
            self.assertEqual(target.read_text(), "original arguments")
          else:
            self.assertFalse(target.exists())

  async def test_deselecting_pending_tool_cannot_execute_the_old_action(self):
    target = Path(self.directory.name) / "removed-tool.txt"
    async with self.client(
      [
        AIMessage(
          content="",
          tool_calls=[
            {
              "id": "removed-action",
              "name": "write_file",
              "args": {"path": str(target), "content": "never"},
            }
          ],
        ),
        AIMessage(content="工具不可用"),
      ]
    ) as client:
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "先等待审批"}
      )
      frames = parse_sse_frames(response.text)
      run_id = frames[0]["data"]["run_id"]
      path = f"/api/threads/{thread_id}/runs/{run_id}"
      events = (await client.get(path + "/events")).json()["data"]
      approval = next(
        event["payload"] for event in events if event["event_type"] == "required"
      )
      await self.update_agent(client, tools=[])
      response = await client.post(
        path + "/approval-decisions",
        json={
          "responses": {
            pending["id"]: {"decisions": [{"type": "approve"}]}
            for pending in approval["interrupts"]
          }
        },
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      history = (await client.get(path + "/messages")).json()["data"]
      results = [
        m["content"]
        for m in history
        if m["content"].get("tool_call_id") == "removed-action"
      ]
      self.assertEqual(len(results), 1)
      self.assertEqual(results[0]["status"], "error")
      self.assertIn("write_file is not a valid tool", results[0]["content"])
      self.assertFalse(target.exists())

  async def test_duplicate_or_malformed_selections_do_not_change_configuration(self):
    reference = {"catalog": "runtime", "id": "add", "name": "add"}
    async with self.client() as client:
      snapshot = (await client.get("/api/agents/builtin-assistant")).json()
      for tools in (
        [reference, reference],
        [{**reference, "id": ""}],
        [{**reference, "catalog": "mcp"}],
        [{**reference, "token": "not-a-reference-field"}],
        None,
      ):
        with self.subTest(tools=tools):
          response = await client.put(
            "/api/agents/builtin-assistant",
            json={
              "configuration": {"name": "不应提交", "tools": tools},
              "version": snapshot["version"],
            },
          )
          self.assertEqual(response.status_code, 422, response.text)
          current = (await client.get("/api/agents/builtin-assistant")).json()
          self.assertEqual(current["configuration"], snapshot["configuration"])

  async def test_only_selected_builtin_is_offered_and_executes(self):
    offered_tools = []

    class RecordingModel(ToolModel):
      def bind_tools(self, tools, **kwargs):
        offered_tools.append([tool.name for tool in tools])
        return self

    model = RecordingModel(
      responses=[
        AIMessage(
          content="",
          tool_calls=[{"id": "sum-action", "name": "add", "args": {"a": 2, "b": 3}}],
        ),
        AIMessage(content="结果是5"),
      ]
    )
    async with self.client(model=model) as client:
      await self.update_agent(
        client, tools=[{"catalog": "runtime", "id": "add", "name": "add"}]
      )
      self.assertEqual(offered_tools, [], "保存不能调用模型")
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "计算2加3"}
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      self.assertTrue(offered_tools)
      self.assertTrue(all(set(names) - {"task"} == {"add"} for names in offered_tools))
      messages = (await client.get(f"/api/threads/{thread_id}/messages")).json()["data"]
      results = [
        message["content"]
        for message in messages
        if message["content"]["type"] == "tool"
      ]
      self.assertEqual(len(results), 1)
      self.assertEqual(results[0]["content"], "5.0")

  async def test_library_selection_runs_by_id_after_rename(self):
    async with self.client() as client:
      creation_response = await client.post(
        "/api/tools",
        json={
          "kind": "python",
          "name": "double_value",
          "display_name": "翻倍计算",
          "source": "def main(value: int):\n    return value * 2\n",
        },
      )
      self.assertEqual(creation_response.status_code, 201, creation_response.text)
      tool_id = creation_response.json()["data"]["id"]
      options = await client.get("/api/tools")
      self.assertEqual(options.status_code, 200, options.text)
      option = next(tool for tool in options.json()["data"] if tool["id"] == tool_id)
      self.assertEqual(option["display_name"], "翻倍计算")
      await self.update_agent(
        client,
        tools=[
          {
            "catalog": "tool_library",
            "id": tool_id,
            "name": "double_value",
          }
        ],
      )
      definition = (await client.get(f"/api/tools/{tool_id}")).json()
      rename_response = await client.put(
        f"/api/tools/{tool_id}",
        json={
          "definition": {
            "kind": "python",
            "name": "multiply_two",
            "display_name": "新展示名",
            "source": "def main(value: int):\n    return value * 2\n",
          },
          "version": definition["version"],
        },
      )
      self.assertEqual(rename_response.status_code, 204, rename_response.text)
      detail = (await client.get("/api/agents/builtin-assistant")).json()
      self.assertEqual(detail["configuration"]["tools"][0]["name"], "double_value")
      self.assertEqual(detail["data"]["tools"][0]["name"], "multiply_two")
      self.assertEqual(detail["data"]["tools"][0]["display_name"], "新展示名")
    responses = [
      AIMessage(
        content="",
        tool_calls=[
          {
            "id": "double-action",
            "name": "multiply_two",
            "args": {"value": 6},
          }
        ],
      ),
      AIMessage(content="结果为12"),
    ]
    async with self.client(responses) as client:
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "翻倍6"}
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      messages = (await client.get(f"/api/threads/{thread_id}/messages")).json()["data"]
      result = next(
        message["content"]
        for message in messages
        if message["content"]["type"] == "tool"
      )
      self.assertIn("12", result["content"])
      self.assertEqual(result["tool_call_id"], "double-action")

  async def test_selected_write_pauses_with_durable_identity_and_can_cancel(self):
    target = Path(self.directory.name) / "requires-approval.txt"
    async with self.client(
      [
        AIMessage(
          content="",
          tool_calls=[
            {
              "id": "write-action",
              "name": "write_file",
              "args": {"path": str(target), "content": "approved"},
            }
          ],
        ),
        AIMessage(content="完成"),
      ]
    ) as client:
      await self.update_agent(
        client, tools=[{"catalog": "runtime", "id": "write_file", "name": "write_file"}]
      )
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "写文件"}
      )
      frames = parse_sse_frames(response.text)
      self.assertEqual(frames[-1]["data"]["status"], "interrupted", response.text)
      run_id = frames[0]["data"]["run_id"]
      facts = (
        await client.get(f"/api/threads/{thread_id}/runs/{run_id}/events")
      ).json()["data"]
      approval = next(
        fact["payload"] for fact in facts if fact["event_type"] == "required"
      )
      action = approval["interrupts"][0]["value"]["action_requests"][0]
      self.assertEqual(
        action["tool_reference"], {"catalog": "runtime", "id": "write_file"}
      )
      self.assertEqual(action["tool_call_id"], "write-action")
      self.assertEqual(action["args"], {"path": str(target), "content": "approved"})
      self.assertFalse(target.exists())
      cancellation_response = await client.post(
        f"/api/threads/{thread_id}/runs/{run_id}/cancel"
      )
      self.assertEqual(
        cancellation_response.status_code, 200, cancellation_response.text
      )
      self.assertFalse(target.exists())

  async def test_empty_selection_has_no_ordinary_tools_or_default_fallback(self):
    offered_tools = []

    class RecordingModel(ToolModel):
      def bind_tools(self, tools, **kwargs):
        offered_tools.extend(tool.name for tool in tools)
        return self

    async with self.client(
      model=RecordingModel(responses=[AIMessage(content="纯聊天")])
    ) as client:
      await self.update_agent(client, tools=[])
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{thread_id}/stream", json={"message": "你好"}
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"],
        "completed",
        response.text,
      )
      self.assertFalse(set(offered_tools) - {"task"})
      self.assertEqual(
        (await client.get("/api/agents/builtin-assistant")).json()["configuration"][
          "tools"
        ],
        [],
      )

  async def test_invalid_references_can_be_saved_but_never_execute_or_rebind(self):
    offered_tools = []

    class RecordingModel(ToolModel):
      def bind_tools(self, tools, **kwargs):
        offered_tools.extend(tool.name for tool in tools)
        return self

    async with self.client(
      model=RecordingModel(responses=[AIMessage(content="不得调用")])
    ) as client:
      payload = {
        "kind": "python",
        "name": "source_tool",
        "display_name": "源码工具",
        "source": "def main():\n    return 1\n",
      }
      tool = (await client.post("/api/tools", json=payload)).json()["data"]
      tool_id = tool["id"]
      reference = {"catalog": "tool_library", "id": tool_id, "name": payload["name"]}
      snapshot = (await client.get(f"/api/tools/{tool_id}")).json()
      disable_response = await client.put(
        f"/api/tools/{tool_id}",
        json={
          "definition": {**payload, "enabled": False},
          "version": snapshot["version"],
        },
      )
      self.assertEqual(disable_response.status_code, 204, disable_response.text)
      for state in ("disabled", "source_missing", "deleted", "builtin_missing"):
        if state == "source_missing":
          snapshot = (await client.get(f"/api/tools/{tool_id}")).json()
          self.assertEqual(
            (
              await client.put(
                f"/api/tools/{tool_id}",
                json={"definition": payload, "version": snapshot["version"]},
              )
            ).status_code,
            204,
          )
          source = (await client.get(f"/api/tools/{tool_id}")).json()["data"][
            "code_path"
          ]
          (self.config_path.parent / source).unlink()
        elif state == "deleted":
          snapshot = (await client.get("/api/tools/library")).json()
          self.assertEqual(
            (
              await client.request(
                "DELETE", f"/api/tools/{tool_id}", json={"version": snapshot["version"]}
              )
            ).status_code,
            204,
          )
          replacement = await client.post("/api/tools", json=payload)
          self.assertEqual(replacement.status_code, 201, replacement.text)
          self.assertNotEqual(replacement.json()["data"]["id"], tool_id)
        elif state == "builtin_missing":
          reference = {"catalog": "runtime", "id": "unknown", "name": "add"}
        with self.subTest(state=state):
          await self.update_agent(client, tools=[reference])
          detail = (await client.get("/api/agents/builtin-assistant")).json()
          self.assertEqual(detail["configuration"]["tools"], [reference])
          self.assertTrue(detail["data"]["tools"][0]["unavailable_reason"])
          thread_id = (await client.post("/api/threads")).json()["thread_id"]
          response = await client.post(
            f"/api/threads/{thread_id}/stream", json={"message": "不应执行"}
          )
          facts = (
            await client.get(
              f"/api/threads/{thread_id}/runs/{parse_sse_frames(response.text)[0]['data']['run_id']}"
            )
          ).json()["data"]
          self.assertEqual(facts["status"], "error", response.text)
          self.assertEqual(offered_tools, [])
