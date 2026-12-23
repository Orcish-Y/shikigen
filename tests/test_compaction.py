import asyncio
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
from agent_fixtures import make_builtin_agent_library
from langchain_core.exceptions import ModelInvalidRequestError
from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from runtime_fixtures import ToolModel
from shikigen.app_config import AppConfig, McpConfig, ModelConfig
from shikigen.checkpoint import make_checkpointer
from shikigen.checkpoint.reader import read_checkpoint
from shikigen.contracts.messages import is_summary_message
from shikigen.runtime.composition import open_runtime
from shikigen.runtime.run_events import RunEventIngestor
from sse_fixtures import parse_sse_frames

from app.server import create_app


def make_reply(text, finish_reason="stop"):
  return AIMessage(
    content=text,
    response_metadata={"finish_reason": finish_reason},
    usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
  )


def extract_compactions(frames):
  return [
    f["data"]
    for f in frames
    if f["event"] == "event" and f["data"]["category"] == "compaction"
  ]


class CompactionTests(unittest.IsolatedAsyncioTestCase):
  async def asyncSetUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    library = make_builtin_agent_library()
    library.agents[0] = library.agents[0].model_copy(
      update={"tools": [], "delegation_enabled": False}
    )
    self.config = AppConfig(
      agent_library=library,
      model=ModelConfig(),
      mcp=McpConfig(),
      storage={"path": str(Path(directory.name) / "chat.db")},
    )
    self.old_text = "old context " * 300
    self.requests = []
    self.responses = []
    self.thread = ""
    owner = self

    class ChatModel(ToolModel):
      async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        owner.requests.append(messages)
        response = owner.responses.pop(0)
        if isinstance(response, asyncio.Event):
          response.set()
          await asyncio.Event().wait()
        if isinstance(response, Exception):
          raise response
        self.responses = [response]
        return await super()._agenerate(messages, stop, run_manager, **kwargs)

    self.model = ChatModel(responses=[])
    async with self.open_client() as client:
      self.thread = (await client.post("/api/threads")).json()["thread_id"]
      for i in range(11):
        self.responses.append(make_reply(f"answer {i}"))
        frames = await self.send_prompt(
          client, self.old_text if i == 0 else f"question {i}"
        )
        self.assertEqual(frames[-1]["data"]["status"], "completed", frames[-2:])
    self.requests.clear()
    self.model.profile = {"max_input_tokens": 1250}

  @asynccontextmanager
  async def open_client(self):
    with patch("shikigen.core.agent.create_chat_model", return_value=self.model):
      async with open_runtime(self.config) as runtime:
        self.runtime = runtime
        app = create_app(runtime=runtime)
        async with (
          app.router.lifespan_context(app),
          httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
          ) as client,
        ):
          yield client

  async def send_prompt(self, client, prompt):
    response = await client.post(
      f"/api/threads/{self.thread}/stream", json={"message": prompt}
    )
    response.raise_for_status()
    return parse_sse_frames(response.text)

  async def test_manual_run_keeps_command_only_in_history_and_restarts(self):
    self.model.profile = None
    self.responses.extend([make_reply("PRIVATE MANUAL"), make_reply("next")])
    command = "/compact 重点保留 {审批}"
    async with self.open_client() as client:
      frames = await self.send_prompt(client, command)
      self.assertEqual(frames[-1]["data"].get("status"), "completed", frames[-2:])
      events = extract_compactions(frames)
      self.assertEqual([e["event_type"] for e in events], ["started", "completed"])
      self.assertNotIn("PRIVATE MANUAL", str(frames))
      self.assertEqual(len(self.requests), 1)
      self.assertIn("重点保留 {审批}", self.requests[0][0].text)
      self.assertNotIn("/compact", self.requests[0][0].text)
      path = f"/api/threads/{self.thread}"
      history = (await client.get(path + "/messages")).json()["data"]
      self.assertEqual(len(history), 23)
      self.assertEqual(history[-1]["content"]["content"], command)
      run_id = frames[-1]["data"]["run_id"]
      run_path = path + "/runs/" + run_id
      self.assertEqual((await client.get(run_path)).json()["data"]["usage"]["calls"], 1)
      replay = parse_sse_frames((await client.get(run_path + "/stream")).text)
      self.assertEqual(extract_compactions(replay), events)
      async with make_checkpointer(self.config) as reader:
        snapshot = await read_checkpoint(reader, self.thread)
        self.assertEqual(snapshot.metadata["run_id"], run_id)
        messages = snapshot.checkpoint["channel_values"]["messages"]
        self.assertEqual(len(messages), 21)
        self.assertEqual(messages[0].id, events[-1]["payload"]["compaction_id"])
        self.assertTrue(is_summary_message(messages[0]))
        # 包括入口快照和中间写入，不能等到收尾再删除命令。
        config = {"configurable": {"thread_id": self.thread, "checkpoint_ns": ""}}
        async for record in reader.alist(config):
          self.assertNotIn("/compact", str(record.checkpoint["channel_values"]))
          self.assertNotIn("/compact", str(record.pending_writes))
          self.assertNotIn("command", record.checkpoint["channel_values"])
    async with self.open_client() as client:
      retry_frames = await self.send_prompt(client, "/compact")
      self.assertNotEqual(retry_frames[-1]["data"]["run_id"], run_id)
      self.assertEqual(extract_compactions(retry_frames)[0]["event_type"], "unchanged")
      self.assertEqual(len(self.requests), 1)
      await self.send_prompt(client, "next question")
      self.assertIn("PRIVATE MANUAL", str(self.requests[-1]))
      self.assertNotIn("/compact", str(self.requests[-1]))
      self.assertNotIn("{审批}", str(self.requests[-1]))

  async def test_compressed_dialogue_is_persisted_and_hidden_from_history(self):
    self.responses.extend([make_reply("PRIVATE SUMMARY"), make_reply("done")])
    async with self.open_client() as client:
      frames = await self.send_prompt(client, "current")
      self.assertEqual(frames[-1]["data"]["status"], "completed", frames[-2:])
      self.assertEqual(len(self.requests), 2)
      self.assertIn(self.old_text, self.requests[0][0].text)
      self.assertNotIn("question 1", self.requests[0][0].text)
      async with make_checkpointer(self.config) as reader:
        snapshot = await read_checkpoint(reader, self.thread)
        assert snapshot
        saved_messages = snapshot.checkpoint["channel_values"]["messages"]
      self.assertIn("PRIVATE SUMMARY", saved_messages[0].text)
      self.assertEqual(saved_messages[-1].text, "done")
      self.assertEqual(
        [m.id for m in self.requests[-1] if m.type != "system"],
        [m.id for m in saved_messages[:-1]],
      )
      self.assertEqual(
        [m.text for m in saved_messages[1::2]],
        [f"question {i}" for i in range(1, 11)] + ["current"],
      )
      self.assertNotIn("PRIVATE SUMMARY", str(frames))
      path = f"/api/threads/{self.thread}"
      history = (await client.get(path + "/messages")).json()["data"]
      self.assertEqual(len(history), 24)
      self.assertEqual(history[0]["content"]["content"], self.old_text)
      self.assertNotIn("PRIVATE SUMMARY", str(history))
      run = path + "/runs/" + frames[-1]["data"]["run_id"]
      events = (await client.get(run + "/events")).json()["data"]
      replay = parse_sse_frames((await client.get(run + "/stream")).text)
      for stream in (frames, replay):
        self.assertEqual([f["data"] for f in stream if f["event"] == "event"], events)
      attempts = [e for e in events if e["category"] == "compaction"]
      self.assertEqual([e["event_type"] for e in attempts], ["started", "completed"])
      start, end = [e["payload"] for e in attempts]
      self.assertEqual(start["compaction_id"], end["compaction_id"])
      self.assertLess(end["tokens_after"], start["tokens_before"])
      usage = (await client.get(run)).json()["data"]["usage"]
      self.assertEqual((usage["calls"], usage["total_tokens"]), (2, 20))

  async def test_toggle_reuses_saved_summary_and_resumes_compaction(self):
    async with self.open_client() as client:

      async def set_auto_compaction(enabled):
        path = "/api/agents/builtin-assistant"
        detail = (await client.get(path)).json()
        response = await client.put(
          path,
          json={
            "version": detail["version"],
            "configuration": {
              "name": detail["configuration"]["name"],
              "auto_compaction_enabled": enabled,
            },
          },
        )
        response.raise_for_status()
        self.assertIs(
          response.json()["configuration"]["auto_compaction_enabled"], enabled
        )

      self.responses.extend([make_reply("PRIVATE FIRST"), make_reply("first")])
      initial_frames = await self.send_prompt(client, "first question")
      self.assertEqual(initial_frames[-1]["data"]["status"], "completed")
      self.assertEqual(len(self.requests), 2)
      self.assertIn("PRIVATE FIRST", self.requests[-1][1].text)

      await set_auto_compaction(False)
      self.responses.append(make_reply("second"))
      # 与首次触发使用同样长度的输入，关闭后应当只调用一次对话模型。
      disabled_frames = await self.send_prompt(client, self.old_text)
      self.assertEqual(
        disabled_frames[-1]["data"]["status"], "completed", disabled_frames[-2:]
      )
      self.assertEqual(extract_compactions(disabled_frames), [])
      self.assertEqual(len(self.requests), 3)
      self.assertIn("PRIVATE FIRST", self.requests[-1][1].text)
      self.assertEqual(self.requests[-1][-1].text, self.old_text)

      await set_auto_compaction(True)
      self.responses.extend([make_reply("PRIVATE NEXT"), make_reply("third")])
      reenabled_frames = await self.send_prompt(client, "third question")
      self.assertEqual(
        reenabled_frames[-1]["data"]["status"], "completed", reenabled_frames[-2:]
      )
      self.assertEqual(len(self.requests), 5)
      self.assertIn("PRIVATE FIRST", self.requests[-2][0].text)
      self.assertIn("PRIVATE NEXT", self.requests[-1][1].text)
      self.assertEqual(
        [e["event_type"] for e in extract_compactions(reenabled_frames)],
        ["started", "completed"],
      )
      history = (await client.get(f"/api/threads/{self.thread}/messages")).json()
      self.assertNotIn(
        "PRIVATE", str((initial_frames, disabled_frames, reenabled_frames, history))
      )

  async def test_dialogue_failure_preserves_summary_across_restart(self):
    self.responses.extend(
      [make_reply("PRIVATE SUMMARY"), RuntimeError("dialogue failed")]
    )
    async with self.open_client() as client:
      frames = await self.send_prompt(client, "first")
      self.assertEqual(frames[-1]["data"]["status"], "error")
      self.assertEqual(
        [e["event_type"] for e in extract_compactions(frames)], ["started", "completed"]
      )
    self.model.profile = None
    self.responses.append(make_reply("answer after restart"))
    async with self.open_client() as client:
      frames = await self.send_prompt(client, "second")
      self.assertEqual(frames[-1]["data"]["status"], "completed", frames[-2:])
      self.assertEqual(len(self.requests), 3)
      self.assertIn("PRIVATE SUMMARY", self.requests[-1][1].text)
      self.assertEqual([m.text for m in self.requests[-1][-2:]], ["first", "second"])
      history = (await client.get(f"/api/threads/{self.thread}/messages")).json()[
        "data"
      ]
      self.assertNotIn("PRIVATE SUMMARY", str(history))

  async def test_unusable_summaries_fall_back_without_leaking(self):
    async with self.open_client() as client:
      for response, reason, status in [
        (ModelInvalidRequestError("PRIVATE ERROR"), "摘要模型调用失败", "failed"),
        (make_reply("   "), "摘要为空", "failed"),
        (make_reply("PRIVATE PARTIAL", "length"), "摘要被截断", "failed"),
        (make_reply("PRIVATE LONG" * 400), "输入没有变小", "unchanged"),
      ]:
        with self.subTest(reason=reason):
          self.responses.extend([response, make_reply("done")])
          frames = await self.send_prompt(client, "continue")
          self.assertEqual(frames[-1]["data"]["status"], "completed", frames[-2:])
          attempts = extract_compactions(frames)
          self.assertEqual([e["event_type"] for e in attempts], ["started", status])
          self.assertIn(reason, attempts[-1]["payload"]["reason"])
          self.assertEqual(self.requests[-1][1].text, self.old_text)
          self.assertNotIn("PRIVATE", str(frames))
          run_id = frames[-1]["data"]["run_id"]
          run = await self.runtime.runs.read_run(self.thread, run_id)
          assert run["usage"] is not None
          calls = 1 if isinstance(response, Exception) else 2
          self.assertEqual(run["usage"]["calls"], calls)
          self.assertEqual(run["usage"]["total_tokens"], 10 * calls)

  async def test_manual_finalization_error_is_live_only_and_blocks_next_send(self):
    self.model.profile = None
    self.responses.append(make_reply("PRIVATE SUMMARY"))
    async with self.open_client() as client:
      with patch(
        "shikigen.runtime.run_execution.finish_checkpoint",
        side_effect=OSError("save failed"),
      ):
        frames = await self.send_prompt(client, "/compact")
      self.assertEqual(frames[-1]["data"]["code"], "run_checkpoint_inconsistent")
      run_id = frames[0]["data"]["run_id"]
    async with self.open_client() as client:
      response = await client.get(f"/api/threads/{self.thread}/runs/{run_id}/stream")
      replay = parse_sse_frames(response.text)
      self.assertEqual(replay[0]["data"]["status"], "completed")
      self.assertEqual(extract_compactions(replay), extract_compactions(frames))
      self.assertNotIn("error", [frame["event"] for frame in replay])
      retry = await client.post(
        f"/api/threads/{self.thread}/stream", json={"message": "继续"}
      )
      self.assertEqual(retry.status_code, 409)
      self.assertEqual(len(self.requests), 1)

  async def test_manual_summary_save_failure_does_not_report_success(self):
    persist_checkpoint = AsyncSqliteSaver.aput

    async def fail_summary_write(saver, config, checkpoint, *args, **kwargs):
      messages = checkpoint["channel_values"].get("messages", [])
      if messages and is_summary_message(messages[0]):
        raise OSError("manual checkpoint failure")
      return await persist_checkpoint(saver, config, checkpoint, *args, **kwargs)

    self.model.profile = None
    self.responses.extend([make_reply("PRIVATE SUMMARY"), make_reply("next")])
    async with self.open_client() as client:
      with patch.object(AsyncSqliteSaver, "aput", fail_summary_write):
        frames = await self.send_prompt(client, "/compact")
      self.assertEqual(extract_compactions(frames)[-1]["event_type"], "completed")
      self.assertEqual(frames[-1]["data"]["status"], "error", frames[-2:])
      await self.send_prompt(client, "继续")
      self.assertIn(self.old_text, str(self.requests[-1]))
      self.assertNotIn("/compact", str(self.requests[-1]))
      self.assertNotIn("PRIVATE SUMMARY", str(self.requests[-1]))

  async def test_checkpoint_failure_after_generation_fails_run_but_not_summary(self):
    persist_checkpoint = AsyncSqliteSaver.aput
    ingest_message = RunEventIngestor.ingest_message
    reply_saved = asyncio.Event()

    async def record_reply(ingestor, content, **kwargs):
      seq = await ingest_message(ingestor, content, **kwargs)
      if content["type"] == "ai" and content["content"] == "answer":
        reply_saved.set()
      return seq

    async def fail_summary_write(saver, config, checkpoint, *args, **kwargs):
      messages = checkpoint["channel_values"].get("messages", [])
      if messages and is_summary_message(messages[0]):
        # 固定故障时序，先提交业务回复，再让图快照写入失败。
        await asyncio.wait_for(reply_saved.wait(), 5)
        raise OSError("checkpoint failure")
      return await persist_checkpoint(saver, config, checkpoint, *args, **kwargs)

    self.responses.extend([make_reply("PRIVATE SUMMARY"), make_reply("answer")])
    async with self.open_client() as client:
      with (
        patch.object(AsyncSqliteSaver, "aput", fail_summary_write),
        patch.object(RunEventIngestor, "ingest_message", record_reply),
      ):
        frames = await self.send_prompt(client, "current")
      self.assertEqual(len(self.requests), 2)
      self.assertTrue(reply_saved.is_set())
      self.assertIn("PRIVATE SUMMARY", self.requests[-1][1].text)
      self.assertEqual(
        [e["event_type"] for e in extract_compactions(frames)], ["started", "completed"]
      )
      self.assertEqual(frames[-1]["event"], "error", frames[-2:])
      self.assertEqual(frames[-1]["data"]["code"], "run_checkpoint_inconsistent")
      run = await self.runtime.runs.read_run(self.thread, frames[0]["data"]["run_id"])
      self.assertEqual(run["status"], "error")
      error = run["error"]
      assert error is not None
      self.assertIn("checkpoint failure", error)
      async with make_checkpointer(self.config) as reader:
        snapshot = await read_checkpoint(reader, self.thread)
        assert snapshot
        messages = snapshot.checkpoint["channel_values"]["messages"]
        self.assertFalse(any(is_summary_message(m) for m in messages))
        self.assertEqual(messages[0].text, self.old_text)
      retry = await client.post(
        f"/api/threads/{self.thread}/stream", json={"message": "retry"}
      )
      self.assertEqual(retry.status_code, 409)
      self.assertEqual(len(self.requests), 2)

  async def test_manual_cancel_timeout_and_retry_preserve_original_context(self):
    started = asyncio.Event()
    self.model.profile = None
    self.responses.extend(
      [started, make_reply("other"), asyncio.Event(), make_reply("retry")]
    )
    async with self.open_client() as client:
      execution = await self.runtime.runs.start_run(self.thread, "/compact")
      await asyncio.wait_for(started.wait(), 10)
      async with make_checkpointer(self.config) as reader:
        snapshot = await read_checkpoint(reader, self.thread)
        self.assertIsNotNone(snapshot)
        self.assertNotIn("/compact", str(snapshot.checkpoint["channel_values"]))
        self.assertNotIn("/compact", str(snapshot.pending_writes))
      for text in ("normal", "/compact"):
        response = await client.post(
          f"/api/threads/{self.thread}/stream", json={"message": text}
        )
        self.assertEqual(response.status_code, 409)
      other = (await client.post("/api/threads")).json()["thread_id"]
      response = await client.post(
        f"/api/threads/{other}/stream", json={"message": "other"}
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      run = await self.runtime.runs.cancel_run(self.thread, execution.run_id)
      self.assertEqual(run["status"], "cancelled")
      with patch(
        "shikigen.middleware.summarization_middleware.SUMMARY_TIMEOUT_SECONDS", 0.4
      ):
        frames = await self.send_prompt(client, "/compact 保留审批")
      self.assertEqual(frames[-1]["data"]["status"], "error", frames[-2:])
      self.assertEqual(
        extract_compactions(frames)[-1]["payload"]["reason"], "摘要生成超时"
      )
    async with self.open_client() as client:
      frames = await self.send_prompt(client, "next")
      self.assertEqual(frames[-1]["data"]["status"], "completed")
      self.assertIn(self.old_text, str(self.requests[-1]))
      self.assertNotIn("/compact", str(self.requests[-1]))
      self.assertEqual(len(self.requests), 4)

  async def test_cancel_during_summary_closes_one_attempt(self):
    summary_started = asyncio.Event()
    self.responses.append(summary_started)
    async with self.open_client():
      execution = await self.runtime.runs.start_run(self.thread, "current")
      await asyncio.wait_for(summary_started.wait(), 10)
      result = await self.runtime.runs.cancel_run(self.thread, execution.run_id)
      self.assertEqual(result["status"], "cancelled")
      events = await self.runtime.runs.list_run_events(self.thread, execution.run_id)
      attempts = [e for e in events if e["category"] == "compaction"]
      self.assertEqual(
        [e["event_type"] for e in attempts], ["compaction_started", "compaction_failed"]
      )
      self.assertIn("取消", attempts[-1]["content"]["reason"])
      self.assertEqual(len(self.requests), 1)

  async def test_timeout_falls_back_without_sending_a_second_summary(self):
    self.responses.extend([asyncio.Event(), make_reply("done")])
    async with self.open_client() as client:
      with patch(
        "shikigen.middleware.summarization_middleware.SUMMARY_TIMEOUT_SECONDS", 0.4
      ):
        frames = await self.send_prompt(client, "current")
      self.assertEqual(frames[-1]["data"]["status"], "completed", frames[-2:])
      self.assertEqual(
        extract_compactions(frames)[-1]["payload"]["reason"], "摘要生成超时"
      )
      self.assertEqual(self.requests[-1][1].text, self.old_text)
      self.assertEqual(len(self.requests), 2)
