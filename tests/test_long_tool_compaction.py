"""通过 HTTP、SSE 和文件型 SQLite 验证同轮工具链压缩与恢复。"""

from pathlib import Path

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage
from langgraph.checkpoint.base import empty_checkpoint
from runtime_fixtures import ToolModel
from shikigen.checkpoint import make_checkpointer
from shikigen.checkpoint.reader import read_checkpoint
from shikigen.contracts.messages import is_summary_message
from shikigen.runtime.run_consistency import (
  RunCheckpointMismatch,
  validate_run_checkpoint_consistency,
)
from sse_fixtures import parse_sse_frames


def make_tool_request(i, name="read_file"):
  args = {"path": f"{i}.txt"}
  if name == "write_file":
    args["content"] = "approved"
  return AIMessage(
    id=f"ai-{i}",
    content="",
    tool_calls=[{"name": name, "args": args, "id": f"call-{i}"}],
  )


async def save_damaged_snapshot(saver, snapshot, messages):
  checkpoint = empty_checkpoint()
  checkpoint["channel_values"] = {"messages": messages}
  checkpoint["channel_versions"] = {"messages": 1}
  await saver.aput(
    snapshot.config, checkpoint, snapshot.metadata, checkpoint["channel_versions"]
  )


class LongToolCompactionTests(AgentApiFixture):
  def setUp(self):
    super().setUp()
    self.root = Path(self.directory.name)
    for i in range(1, 17):
      (self.root / f"{i}.txt").write_text(
        f"record-{i} " + "x" * (4000 if i == 16 else 240), encoding="utf-8"
      )
    assert self.config.agent_library is not None
    agent = self.config.agent_library.agents[0]
    self.config.agent_library.agents[0] = agent.model_copy(
      update={
        "tools": [ref for ref in agent.tools if ref.id in {"read_file", "write_file"}],
        "delegation_enabled": False,
      }
    )
    self.config_path.write_text(self.config.model_dump_json(), encoding="utf-8")
    self.model = ToolModel(
      profile={"max_input_tokens": 2800},
      responses=[
        *(make_tool_request(i) for i in range(1, 17)),
        AIMessage(content="PRIVATE SUMMARY"),
        AIMessage(content="done"),
        AIMessage(content="next"),
      ],
    )

  async def start_chain(self, client):
    self.thread_id = (await client.post("/api/threads")).json()["thread_id"]
    self.path = f"/api/threads/{self.thread_id}"
    response = await client.post(self.path + "/stream", json={"message": "检查文件"})
    response.raise_for_status()
    frames = parse_sse_frames(response.text)
    self.run_id = frames[0]["data"]["run_id"]
    self.run_path = self.path + f"/runs/{self.run_id}"
    self.assertNotIn("PRIVATE SUMMARY", response.text)
    return frames

  async def test_failed_dialogue_after_compaction_can_resume_after_restart(self):
    class FailingModel(ToolModel):
      def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if any(map(is_summary_message, messages)):
          raise RuntimeError("dialogue failed after summary")
        return super()._generate(messages, stop, run_manager, **kwargs)

    self.model = FailingModel(
      profile=self.model.profile, responses=self.model.responses
    )
    async with self.client(model=self.model) as client:
      frames = await self.start_chain(client)
      self.assertEqual(frames[-1]["data"].get("status"), "error", frames[-2:])
      self.assertIn("dialogue failed after summary", str(frames))
    async with self.client([AIMessage(content="recovered")]) as client:
      response = await client.post(self.path + "/stream", json={"message": "继续"})
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )

  async def test_single_large_result_is_preserved_even_when_input_overflows(self):
    for limit, expected_status in [(1400, "completed"), (900, "error")]:
      with self.subTest(limit=limit):
        self.model = ToolModel(
          profile={"max_input_tokens": limit},
          responses=[make_tool_request(16), AIMessage(content="done")],
        )
        async with self.client(model=self.model) as client:
          frames = await self.start_chain(client)
          self.assertEqual(
            frames[-1]["data"].get("status"), expected_status, frames[-2:]
          )
          if expected_status == "error":
            self.assertIn("上下文超限", str(frames))
          self.assertFalse(
            any(f["data"].get("category") == "compaction" for f in frames)
          )
          history = (await client.get(self.path + "/messages")).json()["data"]
          self.assertEqual(
            history[2]["content"]["content"], (self.root / "16.txt").read_text()
          )

  async def test_uncompressed_run_cannot_lose_a_complete_tool_group(self):
    self.model.responses = [
      make_tool_request(1),
      make_tool_request(2),
      AIMessage(content="done"),
    ]
    async with self.client(model=self.model) as client:
      frames = await self.start_chain(client)
      self.assertEqual(frames[-1]["data"]["status"], "completed")
      async with make_checkpointer(self.config) as saver:
        snapshot = await read_checkpoint(saver, self.thread_id)
        assert snapshot
        messages = snapshot.checkpoint["channel_values"]["messages"]
        self.assertEqual(len(messages), 6)
        await save_damaged_snapshot(saver, snapshot, [messages[0], *messages[3:]])
      response = await client.post(self.path + "/stream", json={"message": "继续"})
      self.assertEqual(response.status_code, 409)
      self.assertIn("ai-1", response.text)

  async def test_reject_inconsistent_messages_after_compaction(self):
    parallel_request = make_tool_request(7)
    parallel_request.tool_calls.append(
      {
        "name": "read_file",
        "args": {"path": "1.txt"},
        "id": "parallel",
        "type": "tool_call",
      }
    )
    self.model.responses[6] = parallel_request
    async with self.client(model=self.model) as client:
      frames = await self.start_chain(client)
      self.assertEqual(frames[-1]["data"]["status"], "completed")
      runtime = client._transport.app.state.runtime
      async with make_checkpointer(self.config) as saver:
        snapshot = await read_checkpoint(saver, self.thread_id)
        assert snapshot
        messages = snapshot.checkpoint["channel_values"]["messages"]
        summary, entry, first_request, result = messages[:4]
        self.assertEqual(len(first_request.tool_calls), 2)
        changed_request = first_request.model_copy(deep=True)
        changed_request.tool_calls[0]["args"]["path"] = "changed.txt"
        cases = {
          "工具参数被修改": [summary, entry, changed_request, *messages[3:]],
          "用户原文被修改": [
            summary,
            entry.model_copy(update={"content": "changed"}),
            *messages[2:],
          ],
          "旧摘要": [summary.model_copy(update={"id": "other"}), *messages[1:]],
          "缺少用户": [summary, *messages[2:]],
          "孤立结果": [summary, entry, *messages[3:]],
          "缺少中间组": [*messages[:7], *messages[9:]],
          "缺少并行工具结果": [summary, entry, first_request, *messages[4:]],
          "结果被修改": [
            *messages[:3],
            result.model_copy(update={"content": "changed"}),
            *messages[4:],
          ],
        }
        for scenario, damaged_messages in cases.items():
          with self.subTest(scenario=scenario):
            await save_damaged_snapshot(saver, snapshot, damaged_messages)
            with self.assertRaises(RunCheckpointMismatch):
              await validate_run_checkpoint_consistency(
                runtime.chat_store,
                saver,
                thread_id=self.thread_id,
                run_id=self.run_id,
              )
      response = await client.post(self.path + "/stream", json={"message": "继续"})
      self.assertEqual(response.status_code, 409)

  async def test_resume_approval_before_and_after_compaction(self):
    # 写入请求本身使输入跨线，审批暂停时尚未进入下一次模型调用。
    write_request = make_tool_request(16, "write_file")
    write_request.tool_calls[0]["args"]["content"] = "a" * 4000
    self.model.responses[15] = write_request
    self.model.responses.insert(17, make_tool_request(17, "write_file"))
    (self.root / "16.txt").unlink()
    async with self.client(model=self.model) as client:
      frames = await self.start_chain(client)
      self.assertEqual(frames[-1]["data"]["status"], "interrupted")
      self.assertFalse((self.root / "16.txt").exists())
      self.assertFalse(any(f["data"].get("category") == "compaction" for f in frames))

    for decision, expected_status in [
      ("approve", "interrupted"),
      ("reject", "completed"),
    ]:
      async with self.client(model=self.model) as client:
        events = (await client.get(self.run_path + "/events")).json()["data"]
        approval_request = next(
          e["payload"] for e in reversed(events) if e["event_type"] == "required"
        )
        interrupt_id = approval_request["interrupts"][0]["id"]
        response = await client.post(
          self.run_path + "/approval-decisions",
          json={"responses": {interrupt_id: {"decisions": [{"type": decision}]}}},
        )
        self.assertEqual(response.status_code, 200, response.text)
        frames = parse_sse_frames(response.text)
        self.assertEqual(frames[-1]["data"].get("status"), expected_status, frames[-2:])
        self.assertNotIn("PRIVATE SUMMARY", response.text)
        self.assertEqual((self.root / "16.txt").read_text(), "a" * 4000)
        self.assertFalse((self.root / "17.txt").exists())
        events = (await client.get(self.run_path + "/events")).json()["data"]
        attempts = [e["event_type"] for e in events if e["category"] == "compaction"]
        self.assertEqual(attempts, ["started", "completed"])
        history = (await client.get(self.path + "/messages")).json()["data"]
        results = [
          m["content"]["tool_call_id"]
          for m in history
          if m["content"]["type"] == "tool"
        ]
        self.assertEqual(results.count("call-16"), 1)
        self.assertEqual(results.count("call-17"), int(decision == "reject"))

  async def test_cancel_paused_run_after_compaction(self):
    self.model.responses[17] = make_tool_request(17, "write_file")
    async with self.client(model=self.model) as client:
      frames = await self.start_chain(client)
      self.assertEqual(frames[-1]["data"]["status"], "interrupted")
      response = await client.post(self.run_path + "/cancel")
      self.assertEqual(response.status_code, 200, response.text)
      self.assertFalse((self.root / "17.txt").exists())
      self.assertEqual(
        (await client.get(self.run_path)).json()["data"]["status"], "cancelled"
      )
    async with self.client(model=self.model) as client:
      response = await client.post(self.path + "/stream", json={"message": "继续"})
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )

  async def test_restart_uses_latest_of_two_summaries_in_one_run(self):
    (self.root / "17.txt").write_text("y" * 1450, encoding="utf-8")
    self.model.responses[17:17] = [
      make_tool_request(17),
      AIMessage(content="PRIVATE SUMMARY B"),
    ]
    async with self.client(model=self.model) as client:
      frames = await self.start_chain(client)
      self.assertEqual(frames[-1]["data"].get("status"), "completed", frames[-2:])
      events = (await client.get(self.run_path + "/events")).json()["data"]
      summary_ids = [
        e["payload"]["compaction_id"]
        for e in events
        if e["category"] == "compaction" and e["event_type"] == "completed"
      ]
      self.assertEqual(len(set(summary_ids)), 2)
    async with make_checkpointer(self.config) as reader:
      snapshot = await read_checkpoint(reader, self.thread_id)
      assert snapshot
      messages = snapshot.checkpoint["channel_values"]["messages"]
      self.assertEqual(sum(map(is_summary_message, messages)), 1)
      self.assertEqual(messages[0].id, summary_ids[-1])
      self.assertIn("PRIVATE SUMMARY B", messages[0].text)
      self.assertEqual(messages[2].id, "ai-8")
    async with self.client(model=self.model) as client:
      response = await client.post(self.path + "/stream", json={"message": "继续"})
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )

  async def test_manual_compaction_keeps_ten_complete_groups_and_verifies_summary_id(
    self,
  ):
    self.model.profile = {"max_input_tokens": 50000}
    self.model.responses[16:18] = [
      AIMessage(content="done"),
      AIMessage(content="PRIVATE SUMMARY"),
    ]
    async with self.client(model=self.model) as client:
      frames = await self.start_chain(client)
      self.assertEqual(frames[-1]["data"]["status"], "completed")
      response = await client.post(self.path + "/stream", json={"message": "/compact"})
      self.assertNotIn("PRIVATE SUMMARY", response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      history = (await client.get(self.path + "/messages")).json()["data"]
      self.assertEqual(len(history), 35)
      self.assertEqual(history[-1]["content"]["content"], "/compact")
    async with make_checkpointer(self.config) as reader:
      snapshot = await read_checkpoint(reader, self.thread_id)
      assert snapshot
      messages = snapshot.checkpoint["channel_values"]["messages"]
      self.assertEqual(len(messages), 23)
      self.assertTrue(is_summary_message(messages[0]))
      self.assertEqual(messages[1].text, "检查文件")
      self.assertEqual(
        [m.id for m in messages[2:-1:2]], [f"ai-{i}" for i in range(7, 17)]
      )
      self.assertEqual(messages[-1].text, "done")
      messages[0].id = "unrelated-summary"
      await save_damaged_snapshot(reader, snapshot, messages)
    async with self.client(model=self.model) as client:
      response = await client.post(self.path + "/stream", json={"message": "继续"})
      self.assertEqual(response.status_code, 409)

  async def test_compact_after_16_tools_and_continue_after_restart(self):
    async with self.client(model=self.model) as client:
      frames = await self.start_chain(client)
      self.assertEqual(frames[-1]["data"].get("status"), "completed", frames[-2:])
      events = (await client.get(self.run_path + "/events")).json()["data"]
      attempts = [e for e in events if e["category"] == "compaction"]
      self.assertEqual([e["event_type"] for e in attempts], ["started", "completed"])
      replay = (await client.get(self.run_path + "/stream")).text
      self.assertNotIn("PRIVATE SUMMARY", replay)
      history = (await client.get(self.path + "/messages")).json()["data"]
      self.assertEqual(len(history), 34)
      self.assertIn("record-1 ", history[2]["content"]["content"])
      self.assertNotIn("PRIVATE SUMMARY", str(history))
    async with make_checkpointer(self.config) as reader:
      snapshot = await read_checkpoint(reader, self.thread_id)
      assert snapshot
      messages = snapshot.checkpoint["channel_values"]["messages"]
      self.assertTrue(is_summary_message(messages[0]))
      self.assertEqual(messages[0].id, attempts[-1]["payload"]["compaction_id"])
      self.assertEqual(messages[1].text, "检查文件")
      self.assertEqual(
        [m.id for m in messages[2:-1:2]], [f"ai-{i}" for i in range(7, 17)]
      )
      self.assertEqual(messages[-1].text, "done")
    async with self.client(model=self.model) as client:
      response = await client.post(self.path + "/stream", json={"message": "继续"})
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
