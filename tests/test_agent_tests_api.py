"""草稿测试经公开 HTTP/SSE 验证真实执行与临时隔离。"""

import asyncio
import json

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from runtime_fixtures import ToolModel


class AgentTestsApiTests(AgentApiFixture):
  async def test_unsaved_disabled_draft_runs_without_changing_saved_configuration(self):
    captures = []

    class RecordingModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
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
      async def _agenerate(self, messages, **kwargs):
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

  async def test_repeat_message_starts_new_run_and_rejects_unsupported_tools(
    self,
  ):
    async with self.client() as client:
      path = await self.create_test(client)
      first_response = await self.send_test(client, path)
      self.assertEqual(self.stream_outcome(first_response)["status"], "completed")
      next_response = await self.send_test(client, path)
      self.assertEqual(self.stream_outcome(next_response)["status"], "completed")
      self.assertNotEqual(
        self.stream_run_id(next_response), self.stream_run_id(first_response)
      )
      for draft in (
        {"delegation_enabled": True},
        {"tools": [{"catalog": "runtime", "id": "add", "name": "add"}]},
      ):
        rejection_response = await self.send_test(client, path, **draft)
        self.assertEqual(rejection_response.status_code, 422)
        self.assertEqual(rejection_response.headers["cache-control"], "no-store")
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
      async def _agenerate(self, messages, **kwargs):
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
      async def _astream(self, messages, **kwargs):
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
