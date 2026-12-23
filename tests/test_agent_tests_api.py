"""草稿测试经公开 HTTP/SSE 验证真实执行与临时隔离。"""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from runtime_fixtures import ToolModel
from shikigen.contracts.tool_catalog import ToolReference
from shikigen.persistence.chat_store import ChatStore


class AgentTestsApiTests(AgentApiFixture):
  async def test_reentry_cleanup_closes_old_tests_and_can_be_repeated(self):
    async with self.client() as client:
      previous_test = await self.create_test(client)
      another_previous_test = await self.create_test(client)

      for _ in range(2):
        cleanup = await client.delete("/api/agent-tests")
        self.assertEqual(cleanup.status_code, 204, cleanup.text)
        self.assertEqual(cleanup.headers["cache-control"], "no-store")
      self.assertEqual((await self.send_test(client, previous_test)).status_code, 410)
      self.assertEqual(
        (await self.send_test(client, another_previous_test)).status_code, 410
      )

      next_test = await self.create_test(client)
      self.assertNotEqual(next_test, previous_test)
      next_stream = await self.send_test(client, next_test)
      self.assertEqual(self.stream_outcome(next_stream)["status"], "completed")

  async def test_reentry_cleanup_can_retry_after_store_close_error(self):
    close_store = ChatStore.close

    async def close_with_error(store):
      await close_store(store)
      raise OSError("测试数据库关闭时出错")

    async with self.client() as client:
      test_path = await self.create_test(client)
      with (
        patch.object(ChatStore, "close", autospec=True, side_effect=close_with_error),
        self.assertRaisesRegex(OSError, "测试数据库关闭时出错"),
      ):
        await client.delete("/api/agent-tests")

      cleanup = await client.delete("/api/agent-tests")
      self.assertEqual(cleanup.status_code, 204, cleanup.text)
      self.assertEqual((await self.send_test(client, test_path)).status_code, 410)

  async def test_reentry_cleanup_recovers_test_when_create_response_is_lost(self):
    test_path = asyncio.get_running_loop().create_future()

    def lose_create_response(app):
      async def observed_app(scope, receive, send):
        async def capture_response(frame):
          if frame["type"] == "http.response.body" and not test_path.done():
            identity = json.loads(frame["body"])
            test_path.set_result(f"/api/agent-tests/{identity['test_session_id']}")
            await asyncio.Future()
          await send(frame)

        if scope["method"] == "POST" and scope["path"] == "/api/agent-tests":
          await app(scope, receive, capture_response)
        else:
          await app(scope, receive, send)

      return observed_app

    async with self.client(wrap_app=lose_create_response) as client:
      request = asyncio.create_task(client.post("/api/agent-tests"))
      try:
        previous_test = await asyncio.wait_for(test_path, 15)
      finally:
        request.cancel()
        await asyncio.gather(request, return_exceptions=True)

      cleanup = await client.delete("/api/agent-tests")
      self.assertEqual(cleanup.status_code, 204, cleanup.text)
      self.assertEqual((await self.send_test(client, previous_test)).status_code, 410)

  async def test_reentry_cleanup_waits_for_test_already_being_created(self):
    store_opened, release_creation, cleanup_received = (
      asyncio.Event() for _ in range(3)
    )
    open_private_memory = ChatStore.open_private_memory

    async def open_test_store():
      store = await open_private_memory()
      store_opened.set()
      await release_creation.wait()
      return store

    def observe_cleanup(app):
      async def observed_app(scope, receive, send):
        if scope["method"] == "DELETE" and scope["path"] == "/api/agent-tests":
          cleanup_received.set()
        await app(scope, receive, send)

      return observed_app

    with patch.object(ChatStore, "open_private_memory", side_effect=open_test_store):
      async with self.client(wrap_app=observe_cleanup) as client:
        creation = asyncio.create_task(self.create_test(client))
        cleanup = None
        try:
          await asyncio.wait_for(store_opened.wait(), 15)
          cleanup = asyncio.create_task(client.delete("/api/agent-tests"))
          await asyncio.wait_for(cleanup_received.wait(), 15)
          self.assertFalse(cleanup.done())
        finally:
          release_creation.set()
          await asyncio.wait_for(
            asyncio.gather(creation, *([cleanup] if cleanup else [])), 15
          )
        assert cleanup is not None
        self.assertEqual(cleanup.result().status_code, 204)
        self.assertEqual(
          (await self.send_test(client, creation.result())).status_code, 410
        )

  async def test_unsaved_disabled_draft_runs_without_changing_saved_configuration(self):
    captures = []

    class RecordingModel(ToolModel):
      async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        captures.append(messages)
        return ChatResult(
          generations=[ChatGeneration(message=AIMessage(content="测试回答"))]
        )

    async with self.client(model=RecordingModel(responses=[])) as client:
      original_config_bytes = self.config_path.read_bytes()
      test_path = await self.create_test(client)
      stream = await self.send_test(
        client,
        test_path,
        prompt="草稿指令",
        message="测试问题",
        name="未保存",
        is_enabled=False,
      )
      run_id = self.stream_run_id(stream)
      self.assertIn("测试回答", stream.text)
      self.assertEqual(
        [m.content for m in captures[0] if m.type == "system"], ["草稿指令"]
      )
      self.assertEqual(self.config_path.read_bytes(), original_config_bytes)
      self.assertEqual((await client.get("/api/threads?limit=20")).json()["data"], [])
      for suffix in (
        "/messages",
        f"/runs/{run_id}",
        f"/runs/{run_id}/events",
        f"/runs/{run_id}/stream",
      ):
        self.assertEqual((await client.get(f"{test_path}{suffix}")).status_code, 404)
      self.assertEqual((await client.delete(test_path)).status_code, 204)
      self.assertEqual((await self.send_test(client, test_path)).status_code, 410)

  async def create_test(self, client):
    response = await client.post("/api/agent-tests")
    self.assertEqual(response.status_code, 200, response.text)
    self.assertEqual(set(response.json()), {"test_session_id", "thread_id"})
    return f"/api/agent-tests/{response.json()['test_session_id']}"

  async def send_test(
    self,
    client,
    path,
    *,
    prompt="第一版",
    message="记住 4826",
    **draft,
  ):
    return await client.post(
      f"{path}/stream",
      json={
        "message": message,
        "draft": {
          "name": "临时助手",
          "system_prompt": prompt,
          "tools": [],
          "delegation_enabled": False,
          **draft,
        },
      },
    )

  def stream_frames(self, response):
    self.assertEqual(response.status_code, 200, response.text)
    self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
    self.assertEqual(response.headers["cache-control"], "no-store")
    frames = []
    for frame in response.text.strip().split("\n\n"):
      event, payload = frame.splitlines()
      frames.append(
        (event.removeprefix("event: "), json.loads(payload.removeprefix("data: ")))
      )
    self.assertEqual(frames[0][0], "metadata")
    return frames

  def stream_run_id(self, response):
    return self.stream_frames(response)[0][1]["run_id"]

  def stream_outcome(self, response):
    frames = self.stream_frames(response)
    outcome = next(
      payload["payload"]
      for event, payload in reversed(frames)
      if event == "event" and payload["category"] == "lifecycle"
    )
    self.assertEqual(
      next(
        payload["status"] for kind, payload in reversed(frames) if kind == "metadata"
      ),
      outcome["status"],
    )
    return outcome

  async def test_multiturn_new_draft_retains_history_and_clear_uses_empty_context(self):
    captures, model_names = [], []

    class RecordingModel(ToolModel):
      async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        captures.append(messages)
        return ChatResult(
          generations=[ChatGeneration(message=AIMessage(content="记住了"))]
        )

    def create_model(configuration):
      model_names.append(configuration.default)
      return RecordingModel(responses=[])

    async with self.client(create_model=create_model) as client:
      path = await self.create_test(client)
      first_outcome = self.stream_outcome(
        await self.send_test(client, path, model_name="model-one")
      )
      self.assertEqual(first_outcome["status"], "completed")
      second_response = await self.send_test(
        client, path, prompt="第二版", message="刚才的数字？", model_name="model-two"
      )
      self.assertEqual(self.stream_outcome(second_response)["status"], "completed")
      self.assertEqual(
        [m.content for m in captures[1] if m.type == "system"], ["第二版"]
      )
      self.assertIn("记住 4826", [m.content for m in captures[1]])
      self.assertIn("记住了", [m.content for m in captures[1]])
      self.assertEqual(model_names, ["model-one", "model-two"])
      self.assertEqual((await client.delete(path)).status_code, 204)
      self.assertEqual((await client.delete(path)).status_code, 204)
      self.assertEqual((await client.get(path)).status_code, 405)
      self.assertEqual((await self.send_test(client, path)).status_code, 410)
      second_path = await self.create_test(client)
      self.assertEqual(
        self.stream_outcome(await self.send_test(client, second_path, prompt=None))[
          "status"
        ],
        "completed",
      )
      self.assertEqual([m.content for m in captures[2]], ["记住 4826"])
      self.assertNotEqual(path, second_path)

  async def test_runs_selected_draft_tool_and_reports_missing_tool_through_sse(self):
    model = ToolModel(
      responses=[
        AIMessage(
          content="",
          tool_calls=[{"name": "add", "args": {"a": 13, "b": 29}, "id": "addition"}],
        ),
        AIMessage(content="工具执行完毕"),
      ]
    )
    async with self.client(model=model) as client:
      path = await self.create_test(client)
      response = await self.send_test(
        client, path, tools=[{"catalog": "runtime", "id": "add", "name": "add"}]
      )
      messages = [
        frame["payload"]
        for event, frame in self.stream_frames(response)
        if event == "event" and frame["category"] == "message"
      ]
      tool_result = next(message for message in messages if message["type"] == "tool")
      self.assertEqual(tool_result["tool_call_id"], "addition")
      self.assertEqual(float(tool_result["content"]), 42)
      self.assertEqual(self.stream_outcome(response)["status"], "completed")

      response = await self.send_test(
        client, path, tools=[{"catalog": "runtime", "id": "missing", "name": "missing"}]
      )
      outcome = self.stream_outcome(response)
      self.assertEqual(outcome["status"], "error")
      self.assertIn("missing", outcome["message"])

  async def test_tool_runtime_error_remains_visible_in_test_conversation(self):
    async with self.client(
      [
        AIMessage(
          content="",
          tool_calls=[
            {
              "name": "read_file",
              "args": {"path": "missing-test-file.txt"},
              "id": "read-missing",
            }
          ],
        ),
        AIMessage(content="文件读取失败，已结束"),
      ]
    ) as client:
      path = await self.create_test(client)
      response = await self.send_test(
        client,
        path,
        tools=[{"catalog": "runtime", "id": "read_file", "name": "read_file"}],
      )
      error = next(
        frame["payload"]
        for event, frame in self.stream_frames(response)
        if event == "event"
        and frame["category"] == "message"
        and frame["payload"]["type"] == "tool"
      )
      self.assertEqual(error["tool_call_id"], "read-missing")
      self.assertEqual(error["status"], "error")
      self.assertIn("missing-test-file.txt", error["content"])
      self.assertEqual(self.stream_outcome(response)["status"], "completed")

  async def test_draft_approval_resumes_same_run_with_ordered_decisions(self):
    workspace = Path(self.directory.name)
    approved_path = workspace / "approve.txt"
    rejected_path = workspace / "reject.txt"
    second_path = workspace / "second-approval.txt"
    model_messages = []

    class RecordingModel(ToolModel):
      async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        model_messages.append(messages)
        return await super()._agenerate(
          messages, stop=stop, run_manager=run_manager, **kwargs
        )

    model = RecordingModel(
      responses=[
        AIMessage(
          content="",
          tool_calls=[
            {
              "name": "write_file",
              "args": {"path": str(file), "content": "测试内容"},
              "id": file.stem,
            }
            for file in (approved_path, rejected_path)
          ],
        ),
        AIMessage(
          content="",
          tool_calls=[
            {
              "name": "write_file",
              "args": {"path": str(second_path), "content": "第二次写入"},
              "id": "second-write",
            }
          ],
        ),
        AIMessage(content="审批后的回答"),
      ]
    )
    async with self.client(model=model) as client:
      path = await self.create_test(client)
      response = await self.send_test(
        client,
        path,
        prompt="发送时的指令",
        tools=[{"catalog": "runtime", "id": "write_file", "name": "write_file"}],
      )
      self.assertEqual(self.stream_outcome(response)["status"], "interrupted")
      self.assertFalse(approved_path.exists())
      self.assertFalse(rejected_path.exists())
      run_id, required = self.required_approval(response)
      interrupt = required["interrupts"][0]
      self.assertEqual(
        [action["args"]["path"] for action in interrupt["value"]["action_requests"]],
        [str(approved_path), str(rejected_path)],
      )
      decisions = {
        interrupt["id"]: {
          "decisions": [
            {"type": "approve"},
            {"type": "reject", "message": "保留原文件"},
          ]
        }
      }
      await self.update_agent(client, system_prompt="正式聊天的新指令")
      approval_path = f"{path}/runs/{run_id}/approval-decisions"
      body = {
        "checkpoint_id": required["checkpoint"]["configurable"]["checkpoint_id"],
        "responses": decisions,
      }
      self.assertEqual(
        (
          await client.post(approval_path, json={**body, "checkpoint_id": "stale"})
        ).status_code,
        409,
      )
      self.assertFalse(approved_path.exists())
      next_stream = await client.post(approval_path, json=body)
      next_run_id, next_approval = self.required_approval(next_stream)
      self.assertEqual(next_run_id, run_id)
      self.assertEqual(self.stream_outcome(next_stream)["status"], "interrupted")
      self.assertEqual(approved_path.read_text(encoding="utf-8"), "测试内容")
      self.assertFalse(rejected_path.exists())
      self.assertEqual((await client.post(approval_path, json=body)).status_code, 409)
      self.assertFalse(second_path.exists())
      final_stream = await client.post(
        approval_path, json=self.approve_all(next_approval)
      )
      self.assertEqual(self.stream_run_id(final_stream), run_id)
      self.assertEqual(self.stream_outcome(final_stream)["status"], "completed")
      self.assertIn("审批后的回答", final_stream.text)
      self.assertEqual(second_path.read_text(encoding="utf-8"), "第二次写入")
      self.assertEqual(
        [message.content for message in model_messages[-1] if message.type == "system"],
        ["发送时的指令"],
      )
      self.assertEqual((await client.post(approval_path, json=body)).status_code, 409)
      self.assertEqual((await client.get(f"{path}/stream")).status_code, 405)

  def required_approval(self, response):
    required = next(
      frame["payload"]
      for event, frame in self.stream_frames(response)
      if event == "event" and frame["event_type"] == "required"
    )
    return self.stream_run_id(response), required

  async def test_unreadable_library_preserves_approval_then_removal_invalidates(self):
    target = Path(self.directory.name) / "original.txt"
    async with self.client(
      [
        AIMessage(
          content="",
          tool_calls=[
            {
              "name": "write_file",
              "args": {"path": str(target), "content": "原审批内容"},
              "id": "original-write",
            }
          ],
        ),
        AIMessage(content="下一轮回答"),
      ]
    ) as client:
      created = await client.post(
        "/api/tools",
        json={
          "kind": "python",
          "name": "draft_support",
          "display_name": "草稿辅助",
          "source": "def main():\n    return 'available'\n",
        },
      )
      self.assertEqual(created.status_code, 201, created.text)
      tool_id = created.json()["data"]["id"]
      path = await self.create_test(client)
      response = await self.send_test(
        client,
        path,
        tools=[
          {"catalog": "runtime", "id": "write_file", "name": "write_file"},
          {"catalog": "tool_library", "id": tool_id, "name": "draft_support"},
        ],
      )
      run_id, approval = self.required_approval(response)
      approval_path = f"{path}/runs/{run_id}/approval-decisions"
      body = self.approve_all(approval)
      configuration = self.config_path.read_bytes()
      try:
        self.config_path.write_text("{", encoding="utf-8")
        unavailable = await client.post(approval_path, json=body)
      finally:
        self.config_path.write_bytes(configuration)
      self.assertEqual(unavailable.status_code, 503, unavailable.text)
      self.assertEqual(
        unavailable.json()["detail"]["code"], "approval_configuration_unavailable"
      )
      self.assertFalse(target.exists())

      tool_path = f"/api/tools/{tool_id}"
      version = (await client.get(tool_path)).json()["version"]
      deleted = await client.request("DELETE", tool_path, json={"version": version})
      self.assertEqual(deleted.status_code, 204, deleted.text)
      failed_resume = await client.post(approval_path, json=body)
      self.assertEqual(self.stream_run_id(failed_resume), run_id)
      self.assertEqual(
        self.stream_outcome(failed_resume)["error_code"], "configuration_incompatible"
      )
      self.assertTrue(
        any(
          event == "event" and frame["event_type"] == "invalidated"
          for event, frame in self.stream_frames(failed_resume)
        )
      )
      self.assertFalse(target.exists())
      self.assertEqual(
        self.stream_outcome(await self.send_test(client, path))["status"], "completed"
      )
      self.assertFalse(target.exists())

  async def test_child_test_uses_independent_tool_and_its_own_model(self):
    workspace = Path(self.directory.name)
    target = workspace / "child.txt"
    self.config.subagents.general.model_name = "child-model"
    self.config.subagents.general.tools = [
      ToolReference(catalog="runtime", id="write_file", name="write_file")
    ]
    parent = ToolModel(
      responses=[
        AIMessage(content="", tool_calls=[self.delegate_to_general()]),
        AIMessage(content="主任务完成"),
      ]
    )
    child = ToolModel(
      responses=[
        AIMessage(
          content="",
          tool_calls=[
            {
              "name": "write_file",
              "args": {"path": str(target), "content": "子任务写入"},
              "id": "child-write",
            }
          ],
        ),
        AIMessage(content="子任务完成"),
      ]
    )
    model_names = []

    def create_model(configuration):
      model_names.append(configuration.default)
      return child if configuration.default == "child-model" else parent

    async with self.client(create_model=create_model) as client:
      path = await self.create_test(client)
      stream = await self.send_test(
        client, path, delegation_enabled=True, model_name="draft-model"
      )
      run_id, approval = self.required_approval(stream)
      self.assertEqual(self.stream_outcome(stream)["status"], "interrupted")
      self.assertFalse(target.exists())
      action = approval["interrupts"][0]["value"]["action_requests"][0]
      self.assertEqual(
        action["execution"]["path"],
        [{"tool_call_id": "delegate", "agent_type": "general"}],
      )
      self.assertEqual(model_names, ["draft-model", "child-model"])
      response = await client.post(
        f"{path}/runs/{run_id}/approval-decisions", json=self.approve_all(approval)
      )
      self.assertEqual(self.stream_run_id(response), run_id)
      self.assertEqual(self.stream_outcome(response)["status"], "completed")
      self.assertIn("主任务完成", response.text)
      self.assertEqual(target.read_text(encoding="utf-8"), "子任务写入")
      self.assertEqual((await client.get("/api/threads?limit=20")).json()["data"], [])

  async def test_child_inherits_actual_draft_model_and_respects_explicit_empty_tools(
    self,
  ):
    for child_tools, expected_tool in ((None, "add"), ([], "无")):
      with self.subTest(child_tools=child_tools):
        self.config.subagents.general.tools = child_tools
        await self.assert_child_inherits_model_with_tools(expected_tool)

  async def assert_child_inherits_model_with_tools(self, expected_tool):
    model_invocations = []

    class RecordingModel(ToolModel):
      async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        model_invocations.append((self.name, messages))
        return await super()._agenerate(
          messages, stop=stop, run_manager=run_manager, **kwargs
        )

    model = RecordingModel(
      responses=[
        AIMessage(content="", tool_calls=[self.delegate_to_general()]),
        AIMessage(content="子任务完成"),
        AIMessage(content="主任务完成"),
      ]
    )

    def create_model(configuration):
      model.name = configuration.default
      return model

    async with self.client(create_model=create_model) as client:
      path = await self.create_test(client)
      stream = await self.send_test(
        client,
        path,
        delegation_enabled=True,
        model_name="draft-model",
        tools=[{"catalog": "runtime", "id": "add", "name": "add"}],
      )
      self.assertEqual(self.stream_outcome(stream)["status"], "completed")
      child_prompt = next(
        message.content
        for message in model_invocations[1][1]
        if message.type == "system"
      )
      self.assertEqual(
        [model_name for model_name, _ in model_invocations], ["draft-model"] * 3
      )
      self.assertIn(f"本次实际可用工具：{expected_tool}。", child_prompt)
      self.assertNotIn("可用工具：task", child_prompt)

  async def test_stop_and_clear_pending_approval_without_running_the_tool(self):
    for operation in ("stop", "clear", "reentry"):
      with self.subTest(operation=operation):
        target = Path(self.directory.name) / f"{operation}.txt"
        self.config.subagents.general.tools = [
          ToolReference(catalog="runtime", id="write_file", name="write_file")
        ]
        async with self.client(
          [
            AIMessage(content="", tool_calls=[self.delegate_to_general()]),
            AIMessage(
              content="",
              tool_calls=[
                {
                  "name": "write_file",
                  "args": {"path": str(target), "content": "不能写入"},
                  "id": "child-write",
                }
              ],
            ),
          ]
        ) as client:
          path = await self.create_test(client)
          stream = await self.send_test(client, path, delegation_enabled=True)
          run_id, approval = self.required_approval(stream)
          if operation == "stop":
            response = await client.post(f"{path}/runs/{run_id}/cancel")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["data"]["status"], "cancelled")
            expected_status = 409
          else:
            cleanup = (
              await client.delete(path)
              if operation == "clear"
              else await client.delete("/api/agent-tests")
            )
            self.assertEqual(cleanup.status_code, 204, cleanup.text)
            expected_status = 410
          late = await client.post(
            f"{path}/runs/{run_id}/approval-decisions", json=self.approve_all(approval)
          )
          self.assertEqual(late.status_code, expected_status, late.text)
          self.assertFalse(target.exists())

  async def test_stop_and_clear_wait_for_running_child_tool_cleanup(self):
    for operation in ("stop", "clear", "reentry"):
      with self.subTest(operation=operation):
        await self.assert_waits_for_running_child_tool_cleanup(operation)

  async def assert_waits_for_running_child_tool_cleanup(self, operation):
    entered_tool, entered_cleanup, release_cleanup = (asyncio.Event() for _ in range(3))
    run_identity = asyncio.get_running_loop().create_future()
    self.config.subagents.general.tools = [
      ToolReference(catalog="runtime", id="web_fetch", name="web_fetch")
    ]

    def capture_test_run(app):
      async def observed_app(scope, receive, send):
        async def capture_frame(frame):
          await send(frame)
          body = frame.get("body", b"")
          if not run_identity.done() and body.startswith(b"event: metadata\n"):
            payload = json.loads(body.splitlines()[1].removeprefix(b"data: "))
            run_identity.set_result(payload["run_id"])

        await app(scope, receive, capture_frame)

      return observed_app

    async def fetch_article(*args, **kwargs):
      entered_tool.set()
      try:
        await asyncio.Future()
      finally:
        entered_cleanup.set()
        await release_cleanup.wait()

    with patch(
      "shikigen.tools.builtin.web_fetch.jina_client.fetch", side_effect=fetch_article
    ):
      async with self.client(
        [
          AIMessage(content="", tool_calls=[self.delegate_to_general()]),
          AIMessage(
            content="",
            tool_calls=[
              {
                "name": "web_fetch",
                "args": {"url": "https://example.test"},
                "id": "child-fetch",
              }
            ],
          ),
        ],
        wrap_app=capture_test_run,
      ) as client:
        path = await self.create_test(client)
        invocation = asyncio.create_task(
          self.send_test(client, path, delegation_enabled=True)
        )
        stopping_request = None
        try:
          await asyncio.wait_for(entered_tool.wait(), 20)
          run_id = await asyncio.wait_for(run_identity, 20)
          if operation == "stop":
            request = client.post(f"{path}/runs/{run_id}/cancel")
          elif operation == "clear":
            request = client.delete(path)
          else:
            request = client.delete("/api/agent-tests")
          stopping_request = asyncio.create_task(request)
          await asyncio.wait_for(entered_cleanup.wait(), 20)
          self.assertFalse(stopping_request.done())
        finally:
          release_cleanup.set()
          await asyncio.wait_for(
            asyncio.gather(
              invocation, *([stopping_request] if stopping_request else [])
            ),
            20,
          )
        assert stopping_request is not None
        if operation != "stop":
          self.assertEqual(stopping_request.result().status_code, 204)
          self.assertEqual((await self.send_test(client, path)).status_code, 410)
        else:
          self.assertEqual(stopping_request.result().status_code, 200)
          self.assertEqual(
            stopping_request.result().json()["data"]["status"], "cancelled"
          )
        self.assertEqual(
          self.stream_outcome(invocation.result())["status"], "cancelled"
        )

  @staticmethod
  def delegate_to_general():
    return {
      "name": "task",
      "args": {"description": "在工作区里执行测试任务", "agent_type": "general"},
      "id": "delegate",
    }

  @staticmethod
  def approve_all(approval):
    return {
      "checkpoint_id": approval["checkpoint"]["configurable"]["checkpoint_id"],
      "responses": {
        interrupt["id"]: {
          "decisions": [
            {"type": "approve"} for _ in interrupt["value"]["action_requests"]
          ]
        }
        for interrupt in approval["interrupts"]
      },
    }

  async def test_compact_in_editor_uses_the_same_command_and_continues(self):
    requests = []

    class RecordingModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        requests.append(messages)
        return await super()._agenerate(messages, **kwargs)

    model = RecordingModel(
      responses=[
        *(AIMessage(content=f"回答 {i}") for i in range(11)),
        AIMessage(content="PRIVATE SUMMARY"),
        AIMessage(content="继续回答"),
      ]
    )
    async with self.client(model=model) as client:
      path = await self.create_test(client)

      async def send(message):
        response = await self.send_test(
          client, path, message=message, auto_compaction_enabled=False
        )
        self.assertEqual(self.stream_outcome(response)["status"], "completed")
        return self.stream_frames(response)

      await send("/compact")
      self.assertEqual(requests, [])
      for i in range(11):
        await send("历史 " * 500 if i == 0 else f"问题 {i}")
      frames = await send("/compact 保留审批依据")
      self.assertEqual(len(requests), 12)
      self.assertIn("保留审批依据", requests[-1][0].text)
      self.assertNotIn("PRIVATE SUMMARY", str(frames))
      self.assertEqual(
        [
          event["event_type"]
          for kind, event in frames
          if kind == "event" and event["category"] == "compaction"
        ],
        ["started", "completed"],
      )
      await send("继续")
      self.assertEqual(len(requests), 13)
      self.assertIn("PRIVATE SUMMARY", str(requests[-1]))
      self.assertNotIn("/compact", str(requests[-1]))
      self.assertNotIn("保留审批依据", str(requests[-1]))

  async def test_repeat_message_starts_new_run(self):
    async with self.client() as client:
      path = await self.create_test(client)
      first_response = await self.send_test(client, path)
      self.assertEqual(self.stream_outcome(first_response)["status"], "completed")
      next_response = await self.send_test(client, path)
      self.assertEqual(self.stream_outcome(next_response)["status"], "completed")
      self.assertNotEqual(
        self.stream_run_id(next_response), self.stream_run_id(first_response)
      )
      messages = [
        payload["payload"]
        for event, payload in self.stream_frames(next_response)
        if event == "event" and payload["category"] == "message"
      ]
      self.assertEqual(
        len([message for message in messages if message["type"] == "human"]), 1
      )
      other = await self.create_test(client)
      self.assertNotEqual(path, other)
      self.assertEqual(
        (
          await client.post(f"{other}/runs/{self.stream_run_id(first_response)}/cancel")
        ).status_code,
        404,
      )

  async def test_active_run_uses_snapshot_and_close_waits_for_model_exit(self):
    model_entered_event, model_cancelled_event, release_model_event = (
      asyncio.Event(),
      asyncio.Event(),
      asyncio.Event(),
    )
    captures = []

    class BlockingModel(ToolModel):
      async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        captures.append(messages)
        model_entered_event.set()
        try:
          await asyncio.Event().wait()
        finally:
          model_cancelled_event.set()
          await release_model_event.wait()
        return ChatResult(
          generations=[ChatGeneration(message=AIMessage(content="不应正常完成"))]
        )

    async with self.client(model=BlockingModel(responses=[])) as client:
      path = await self.create_test(client)
      send_task = asyncio.create_task(self.send_test(client, path))
      try:
        await asyncio.wait_for(model_entered_event.wait(), 20)
        blocked_response = await self.send_test(client, path, prompt="新配置")
        self.assertEqual(blocked_response.status_code, 409)
        close_task = asyncio.create_task(client.delete(path))
        await asyncio.wait_for(model_cancelled_event.wait(), 20)
        self.assertFalse(close_task.done())
        self.assertEqual((await self.send_test(client, path)).status_code, 409)
        self.assertEqual(
          [m.content for m in captures[0] if m.type == "system"], ["第一版"]
        )
      finally:
        release_model_event.set()
      self.assertEqual((await asyncio.wait_for(close_task, 20)).status_code, 204)
      self.stream_run_id(await asyncio.wait_for(send_task, 20))
      self.assertEqual((await self.send_test(client, path)).status_code, 410)

  async def test_cancel_then_continue_and_formal_chat_are_independent(self):
    partial_message_sent = asyncio.Event()
    release_model = asyncio.Event()
    run_id = None
    partial_text = "取消前输出的正文"

    def capture_test_sse(app):
      async def observed_app(scope, receive, send):
        if not (
          scope["path"].startswith("/api/agent-tests/")
          and scope["path"].endswith("/stream")
        ):
          await app(scope, receive, send)
          return

        async def capture_frame(message):
          nonlocal run_id
          await send(message)
          if message["type"] != "http.response.body" or not message.get("body"):
            return
          event, payload, *_ = message["body"].decode().splitlines()
          frame = json.loads(payload.removeprefix("data: "))
          if event == "event: metadata":
            run_id = frame["run_id"]
          if event == "event: delta" and frame["value"] == partial_text:
            partial_message_sent.set()

        await app(scope, receive, capture_frame)

      return observed_app

    class SelectiveModel(ToolModel):
      async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        if messages[-1].content == "等待":
          yield ChatGenerationChunk(
            message=AIMessageChunk(id="partial", content=partial_text)
          )
          await release_model.wait()
        yield ChatGenerationChunk(message=AIMessageChunk(content="正常完成"))

    async with self.client(
      model=SelectiveModel(responses=[]), wrap_app=capture_test_sse
    ) as client:
      path = await self.create_test(client)
      send_task = asyncio.create_task(self.send_test(client, path, message="等待"))
      try:
        await asyncio.wait_for(partial_message_sent.wait(), 20)
        cancelled_run_id = run_id
        self.assertIsNotNone(cancelled_run_id)
        thread_response = await client.post("/api/threads")
        thread_id = thread_response.json()["thread_id"]
        formal_response = await client.post(
          f"/api/threads/{thread_id}/stream", json={"message": "正式会话"}
        )
        self.assertEqual(formal_response.status_code, 200, formal_response.text)
        self.assertIn('"status":"completed"', formal_response.text.replace(" ", ""))
        cancel_response = await client.post(f"{path}/runs/{cancelled_run_id}/cancel")
        self.assertEqual(cancel_response.status_code, 200, cancel_response.text)
        self.assertEqual(cancel_response.json()["data"]["status"], "cancelled")
      finally:
        release_model.set()
        cancelled_stream = await asyncio.wait_for(send_task, 20)
      self.assertEqual(self.stream_run_id(cancelled_stream), cancelled_run_id)
      self.assertEqual(self.stream_outcome(cancelled_stream)["status"], "cancelled")
      self.assertEqual(
        [
          payload["payload"]["content"]
          for event, payload in self.stream_frames(cancelled_stream)
          if event == "event"
          and payload["category"] == "message"
          and payload["payload"].get("generation_status") == "cancelled"
        ],
        [partial_text],
      )
      next_run = self.stream_outcome(await self.send_test(client, path, message="继续"))
      self.assertEqual(next_run["status"], "completed")
      await client.delete(path)
      formal_messages = (await client.get(f"/api/threads/{thread_id}/messages")).json()[
        "data"
      ]
      self.assertEqual(
        [message["content"]["content"] for message in formal_messages],
        ["正式会话", [{"index": 0, "text": "正常完成", "type": "text"}]],
      )

  async def test_test_message_never_reaches_disk(self):
    unique_marker = "private-test-no-disk-073b41"
    async with self.client() as client:
      path = await self.create_test(client)
      response = await self.send_test(client, path, message=unique_marker)
      self.assertEqual(self.stream_outcome(response)["status"], "completed")
      self.assertIn(unique_marker, response.text)
    for candidate in self.config_path.parent.rglob("*"):
      if candidate.is_file():
        self.assertNotIn(unique_marker.encode(), candidate.read_bytes(), str(candidate))

  async def test_model_assembly_failure_streams_error_and_test_can_retry(self):
    def fail_model_creation(configuration):
      if configuration.default == "invalid-model":
        raise ValueError("模型配置不可用")
      return ToolModel(responses=[AIMessage(content="已修复")])

    async with self.client(create_model=fail_model_creation) as client:
      path = await self.create_test(client)
      response = await self.send_test(client, path, model_name="invalid-model")
      outcome = self.stream_outcome(response)
      self.assertEqual(outcome["status"], "error")
      self.assertIn("模型配置不可用", outcome["message"])
      self.assertEqual(outcome["error_code"], "execution_failed")
      outcome = self.stream_outcome(await self.send_test(client, path, model_name=None))
      self.assertEqual(outcome["status"], "completed")
