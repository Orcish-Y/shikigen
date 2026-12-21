"""固定委派通过真实HTTP、Runtime与checkpoint执行，不替换运行服务。"""

import asyncio
import json
import os
import shlex
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from agent_management_fixtures import AgentApiFixture
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field
from runtime_fixtures import ToolModel
from shikigen.app_config import SubagentConfig
from shikigen.contracts.tool_catalog import ToolReference
from shikigen.core.approval import APPROVAL_POLICY
from sse_fixtures import parse_sse_frames


def build_delegation_message(agent_type="general", call_id="delegate-1"):
  return AIMessage(
    content="",
    tool_calls=[
      {
        "name": "task",
        "args": {"description": "完成工作区任务", "agent_type": agent_type},
        "id": call_id,
      }
    ],
  )


def build_write_file_message(path, call_id="child-write"):
  return AIMessage(
    content="",
    tool_calls=[
      {
        "name": "write_file",
        "args": {"path": str(path), "content": "approved child"},
        "id": call_id,
      }
    ],
  )


class RecordingToolModel(ToolModel):
  bound_tool_names: list[list[str]] = Field(default_factory=list)
  bound_tool_schemas: list[list[dict]] = Field(default_factory=list)
  model_inputs: list[list] = Field(default_factory=list)

  def bind_tools(self, tools, **kwargs):
    self.bound_tool_names.append([tool.name for tool in tools])
    self.bound_tool_schemas.append([convert_to_openai_tool(tool) for tool in tools])
    return self

  async def _agenerate(self, messages, **kwargs):
    self.model_inputs.append(messages)
    return await super()._agenerate(messages, **kwargs)


class FixedSubagentsApiTests(AgentApiFixture):
  async def test_async_child_tool_cleanup_failure_keeps_run_cancelled(self):
    tool_wait_event = asyncio.Event()
    tool_cleanup_event = asyncio.Event()

    async def fetch_with_cleanup_failure(*args, **kwargs):
      tool_wait_event.set()
      try:
        await asyncio.Future()
      except asyncio.CancelledError:
        tool_cleanup_event.set()
        raise RuntimeError("async_tool_cleanup_failure") from None

    self.config.subagents.general.tools = [
      ToolReference(catalog="runtime", id="web_fetch", name="web_fetch")
    ]
    async with self.client(
      [
        build_delegation_message(),
        AIMessage(
          content="",
          tool_calls=[
            {
              "name": "web_fetch",
              "id": "child-fetch",
              "args": {"url": "https://example.test"},
            }
          ],
        ),
      ]
    ) as client:
      thread_id = (await client.post("/api/threads")).json()["thread_id"]
      with patch(
        "shikigen.tools.builtin.web_fetch.jina_client.fetch",
        side_effect=fetch_with_cleanup_failure,
      ):
        invocation = asyncio.create_task(
          client.post(f"/api/threads/{thread_id}/stream", json={"message": "委派"})
        )
        try:
          await asyncio.wait_for(tool_wait_event.wait(), 10)
          threads = (await client.get("/api/threads?limit=20")).json()["data"]
          run_id = next(
            thread["run_id"] for thread in threads if thread["id"] == thread_id
          )
          run_path = f"/api/threads/{thread_id}/runs/{run_id}"
          response = await client.post(run_path + "/cancel")
          self.assertEqual(response.status_code, 200, response.text)
        finally:
          await asyncio.wait_for(invocation, 10)
      snapshot = (await client.get(run_path)).json()["data"]
      self.assertTrue(tool_cleanup_event.is_set())
      self.assertEqual(snapshot["status"], "cancelled")
      self.assertIsNone(snapshot["error"])

  async def test_cancel_waits_for_async_child_tools_thread_work_to_exit(self):
    extraction_started_event = threading.Event()
    extraction_release_event = threading.Event()
    target = Path(self.directory.name) / "article-extracted.txt"

    def extract_article_with_gate(html_content):
      extraction_started_event.set()
      if not extraction_release_event.wait(15):
        raise TimeoutError("article extraction was not released")
      target.write_text("extraction finished", encoding="utf-8")
      return SimpleNamespace(to_markdown=lambda: "article")

    self.config.subagents.general.tools = [
      ToolReference(catalog="runtime", id="web_fetch", name="web_fetch")
    ]
    with (
      patch(
        "shikigen.tools.builtin.web_fetch.jina_client.fetch",
        new=AsyncMock(return_value="html"),
      ),
      patch(
        "shikigen.tools.builtin.web_fetch.html_readability_extractor.extract_article",
        side_effect=extract_article_with_gate,
      ),
    ):
      async with self.client(
        [
          build_delegation_message(),
          AIMessage(
            content="",
            tool_calls=[
              {
                "name": "web_fetch",
                "id": "child-fetch",
                "args": {"url": "https://example.test"},
              }
            ],
          ),
        ]
      ) as client:
        thread_id = (await client.post("/api/threads")).json()["thread_id"]
        invocation = asyncio.create_task(
          client.post(f"/api/threads/{thread_id}/stream", json={"message": "委派"})
        )
        cancellation = None
        try:

          async def wait_for_extraction():
            while not extraction_started_event.is_set():
              await asyncio.sleep(0.01)

          await asyncio.wait_for(wait_for_extraction(), 10)
          threads = (await client.get("/api/threads?limit=20")).json()["data"]
          run_id = next(
            thread["run_id"] for thread in threads if thread["id"] == thread_id
          )
          run_path = f"/api/threads/{thread_id}/runs/{run_id}"
          cancellation = asyncio.create_task(client.post(run_path + "/cancel"))
          with self.assertRaises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(cancellation), 1)
          self.assertFalse(target.exists())
        finally:
          extraction_release_event.set()
          await asyncio.wait_for(
            asyncio.gather(
              invocation, *([cancellation] if cancellation is not None else [])
            ),
            15,
          )
        self.assertTrue(target.exists())
        self.assertEqual(
          (await client.get(run_path)).json()["data"]["status"], "cancelled"
        )

  async def test_real_process_restart_resumes_the_fixed_child_approval(self):
    receipt_path = Path(self.directory.name) / "receipt.json"
    target = Path(self.directory.name) / "process-result.txt"
    for phase in ("pause", "resume"):
      process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(Path(__file__).with_name("fixed_subagent_process.py")),
        str(self.config_path),
        phase,
        str(receipt_path),
        str(target),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
      )
      try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), 30)
      except TimeoutError:
        process.kill()
        stdout, stderr = await process.communicate()
        self.fail(f"process timeout: {phase}: {stdout!r} {stderr!r}")
      self.assertEqual(process.returncode, 0, (stdout, stderr))
      receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
      self.assertEqual(
        receipt["status"], "interrupted" if phase == "pause" else "completed"
      )
      if phase == "pause":
        self.assertFalse(target.exists())
    self.assertEqual(target.read_text(encoding="utf-8"), "after process restart")

  async def test_invalid_explicit_child_model_reports_error_without_parent_fallback(
    self,
  ):
    for blank_model_name in ("", " ", "\t"):
      with (
        self.subTest(blank_model_name=blank_model_name),
        self.assertRaises(ValueError),
      ):
        SubagentConfig(model_name=blank_model_name)
    self.config.subagents.general.model_name = "unavailable-child-model"
    parent = RecordingToolModel(
      responses=[
        build_delegation_message(),
        AIMessage(content="must not recover silently"),
      ]
    )

    def create_model(config):
      if config.default == "unavailable-child-model":
        raise ValueError("unavailable-child-model")
      return parent

    async with self.client(create_model=create_model) as client:
      _, run_path, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "error", frames)
      self.assertEqual(len(parent.model_inputs), 1)
      events = (await client.get(run_path + "/events")).json()["data"]
      self.assertTrue(any("unavailable-child-model" in str(event) for event in events))

  async def test_empty_tools_keep_prompts_and_inherit_actual_parent_model(
    self,
  ):
    self.config.subagents.general.tools = []
    self.config.subagents.bash.tools = []
    for agent_type in ("general", "bash"):
      with self.subTest(agent_type=agent_type):
        model = RecordingToolModel(
          responses=[
            build_delegation_message(agent_type),
            AIMessage(content="child result"),
            AIMessage(content="parent result"),
          ]
        )
        configured_models = []

        def create_model(config, configured_models=configured_models, model=model):
          configured_models.append(config.default)
          return model

        async with self.client(create_model=create_model) as client:
          await self.update_agent(
            client, model_name="actual-parent", system_prompt=None, tools=[]
          )
          _, _, frames = await self.start_delegation(client)
          self.assertEqual(frames[-1]["data"]["status"], "completed", frames)
          self.assertEqual(configured_models, ["actual-parent"])
          self.assertEqual(len(model.model_inputs), 3)
          self.assertFalse(
            any(message.type == "system" for message in model.model_inputs[0])
          )
          child_prompt = model.model_inputs[1][0]
          self.assertEqual(child_prompt.type, "system")
          self.assertIn("本次实际可用工具：无", child_prompt.content)
          self.assertEqual(model.bound_tool_names, [["task"], ["task"]])

  async def test_task_exposes_only_the_existing_model_facing_arguments(self):
    model = RecordingToolModel(
      responses=[
        build_delegation_message(),
        AIMessage(content="child"),
        AIMessage(content="done"),
      ]
    )
    async with self.client(model=model) as client:
      _, _, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "completed", frames)
      schema = next(
        tool["function"]
        for tool in model.bound_tool_schemas[0]
        if tool["function"]["name"] == "task"
      )
      self.assertEqual(
        set(schema["parameters"]["properties"]), {"description", "agent_type"}
      )

  async def test_unrelated_type_failure_does_not_invalidate_an_existing_child_approval(
    self,
  ):
    target = Path(self.directory.name) / "unrelated-type.txt"
    async with self.client(
      [build_delegation_message(), build_write_file_message(target)]
    ) as client:
      _, run_path, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "interrupted")
      required = await self.get_required_approval(client, run_path)
    app_configuration = self.read_configuration()
    app_configuration["subagents"]["bash"]["tools"] = [
      {"catalog": "runtime", "id": "missing-native", "name": "missing-native"}
    ]
    self.save_configuration(app_configuration)
    async with self.client(
      [AIMessage(content="子完成"), AIMessage(content="完成")], load_from_source=True
    ) as client:
      snapshot = (await client.get(run_path)).json()["data"]
      self.assertEqual(snapshot["status"], "interrupted")
      response = await client.post(
        run_path + "/approval-decisions", json=self.build_approval_decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(target.read_text(encoding="utf-8"), "approved child")

  async def test_child_model_cleanup_failure_keeps_run_cancelled_after_resume(self):
    model_wait_event = asyncio.Event()
    cleanup_failure_event = asyncio.Event()
    generations = 0

    class FailingChildModel(ToolModel):
      async def _agenerate(self, messages, **kwargs):
        nonlocal generations
        generations += 1
        if generations == 3:
          model_wait_event.set()
          try:
            await asyncio.Future()
          except asyncio.CancelledError:
            cleanup_failure_event.set()
            raise RuntimeError("child_cleanup_failure") from None
        return await super()._agenerate(messages, **kwargs)

    target = Path(self.directory.name) / "before-error.txt"
    model = FailingChildModel(
      responses=[build_delegation_message(), build_write_file_message(target)]
    )
    async with self.client(model=model) as client:
      _, run_path, _ = await self.start_delegation(client)
      required = await self.get_required_approval(client, run_path)
      continuation = asyncio.create_task(
        client.post(
          run_path + "/approval-decisions", json=self.build_approval_decisions(required)
        )
      )
      try:
        await asyncio.wait_for(model_wait_event.wait(), 10)
        response = await client.post(run_path + "/cancel")
        self.assertEqual(response.status_code, 200, response.text)
      finally:
        await asyncio.wait_for(continuation, 10)
      snapshot = (await client.get(run_path)).json()["data"]
      self.assertTrue(cleanup_failure_event.is_set())
      self.assertEqual(snapshot["status"], "cancelled")
      self.assertIsNone(snapshot["error"])
      self.assertEqual(target.read_text(encoding="utf-8"), "approved child")

  async def test_cancel_waits_for_a_running_native_child_tool_to_exit(self):
    root = Path(self.directory.name)
    started_path, release_path, finished_path = [
      root / name for name in ("started", "release", "finished")
    ]
    script = root / "controlled_tool.py"
    script.write_text(
      "import time\nfrom pathlib import Path\n"
      "root = Path(__file__).parent\n"
      "(root / 'started').touch()\n"
      "deadline = time.monotonic() + 12\n"
      "while not (root / 'release').exists() and time.monotonic() < deadline:\n"
      "    time.sleep(0.01)\n"
      "(root / 'finished').touch()\n",
      encoding="utf-8",
    )
    command = (subprocess.list2cmdline if os.name == "nt" else shlex.join)(
      [sys.executable, str(script)]
    )
    response = AIMessage(
      content="",
      tool_calls=[
        {"name": "bash", "args": {"command": command}, "id": "blocked-command"}
      ],
    )
    async with self.client(
      [
        build_delegation_message("bash"),
        response,
        AIMessage(content="子完成"),
        AIMessage(content="完成"),
      ]
    ) as client:
      _, run_path, _ = await self.start_delegation(client)
      required = await self.get_required_approval(client, run_path)
      continuation = asyncio.create_task(
        client.post(
          run_path + "/approval-decisions", json=self.build_approval_decisions(required)
        )
      )
      cancellation = None
      try:

        async def wait_for_start():
          while not started_path.exists():
            await asyncio.sleep(0.01)

        await asyncio.wait_for(wait_for_start(), 10)
        cancellation = asyncio.create_task(client.post(run_path + "/cancel"))
        with self.assertRaises(TimeoutError):
          await asyncio.wait_for(asyncio.shield(cancellation), 1)
        self.assertFalse(finished_path.exists())
      finally:
        release_path.touch()
        await asyncio.wait_for(
          asyncio.gather(
            continuation, *([cancellation] if cancellation is not None else [])
          ),
          15,
        )
      self.assertTrue(finished_path.exists())
      snapshot = (await client.get(run_path)).json()["data"]
      self.assertEqual(snapshot["status"], "cancelled")

  async def test_restart_resumes_the_original_child_without_repeating_its_model(self):
    target = Path(self.directory.name) / "restart.txt"
    async with self.client(
      [build_delegation_message(), build_write_file_message(target)]
    ) as client:
      _, run_path, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "interrupted", frames)
      required = await self.get_required_approval(client, run_path)
    async with self.client(
      [AIMessage(content="原子任务完成"), AIMessage(content="主任务完成")]
    ) as client:
      response = await client.post(
        run_path + "/approval-decisions", json=self.build_approval_decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      self.assertEqual(target.read_text(encoding="utf-8"), "approved child")

  async def test_parallel_children_can_approve_identical_local_tool_call_ids(self):
    await self.check_parallel_child_decisions(reject_second=False)

  async def test_parallel_children_apply_mixed_decisions_to_identical_call_ids(self):
    await self.check_parallel_child_decisions(reject_second=True)

  async def check_parallel_child_decisions(self, *, reject_second):
    targets = [Path(self.directory.name) / name for name in ("left.txt", "right.txt")]
    calls = [
      build_delegation_message("general", "left").tool_calls[0],
      build_delegation_message("bash", "right").tool_calls[0],
    ]
    responses = [
      AIMessage(content="", tool_calls=calls),
      *[build_write_file_message(target) for target in targets],
      AIMessage(content="left done"),
      AIMessage(content="right done"),
      AIMessage(content="all done"),
    ]
    async with self.client(responses) as client:
      _, run_path, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "interrupted", frames)
      required = await self.get_required_approval(client, run_path)
      self.assertEqual(len(required["interrupts"]), 2)
      self.assertEqual(
        len({pending["namespace"] for pending in required["interrupts"]}), 2
      )
      self.assertTrue(all(not target.exists() for target in targets))
      decisions = self.build_approval_decisions(required)
      for pending in required["interrupts"]:
        action = pending["value"]["action_requests"][0]
        self.assertEqual(action["tool_call_id"], "child-write")
        if reject_second and action["args"]["path"] == str(targets[1]):
          decisions["responses"][pending["id"]]["decisions"][0]["type"] = "reject"
      response = await client.post(run_path + "/approval-decisions", json=decisions)
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      self.assertEqual(targets[0].read_text(encoding="utf-8"), "approved child")
      if reject_second:
        self.assertFalse(targets[1].exists())
      else:
        self.assertEqual(targets[1].read_text(encoding="utf-8"), "approved child")

  async def test_child_approval_cannot_move_to_another_call_after_restart(self):
    target = Path(self.directory.name) / "changed-policy.txt"
    request = build_write_file_message(target)
    request.tool_calls.append(
      {
        "id": "child-read",
        "name": "read_file",
        "args": {"path": str(target)},
        "type": "tool_call",
      }
    )
    async with self.client([build_delegation_message(), request]) as client:
      _, run_path, _ = await self.start_delegation(client)
      required = await self.get_required_approval(client, run_path)
      actions = required["interrupts"][0]["value"]["action_requests"]
      self.assertEqual([action["tool_call_id"] for action in actions], ["child-write"])
    with patch.dict(APPROVAL_POLICY, {"write_file": False, "read_file": True}):
      async with self.client() as client:
        self.assertEqual(
          (await client.get(run_path)).json()["data"]["status"], "interrupted"
        )
        self.assertFalse(target.exists())
        response = await client.post(
          run_path + "/approval-decisions", json=self.build_approval_decisions(required)
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(parse_sse_frames(response.text)[-1]["data"]["status"], "error")
        run = (await client.get(run_path)).json()["data"]
        self.assertEqual(run["error_code"], "execution_failed")
        self.assertIn("审批决定与当前工具调用不匹配", run["error"])
        self.assertFalse(target.exists())

  async def test_inherited_tool_removal_returns_an_error_to_the_child(self):
    target = Path(self.directory.name) / "removed.txt"
    async with self.client(
      [build_delegation_message(), build_write_file_message(target)]
    ) as client:
      thread_path, run_path, _ = await self.start_delegation(client)
      required = await self.get_required_approval(client, run_path)
      await self.update_agent(client, tools=[])
    model = RecordingToolModel(
      responses=[
        AIMessage(content="工具已移除"),
        AIMessage(content="主任务完成"),
        AIMessage(content="new run"),
      ]
    )
    async with self.client(model=model) as client:
      self.assertEqual(
        (await client.get(run_path)).json()["data"]["status"], "interrupted"
      )
      self.assertEqual(model.model_inputs, [])
      response = await client.post(
        run_path + "/approval-decisions", json=self.build_approval_decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      snapshot = (await client.get(run_path)).json()["data"]
      self.assertEqual(snapshot["status"], "completed")
      self.assertEqual(len(model.model_inputs), 2)
      result = model.model_inputs[0][-1]
      self.assertIsInstance(result, ToolMessage)
      self.assertEqual(result.tool_call_id, "child-write")
      self.assertEqual(result.status, "error")
      self.assertIn("write_file is not a valid tool", result.content)
      self.assertEqual(model.model_inputs[1][-1].content, "工具已移除")
      response = await client.post(
        thread_path + "/stream", json={"message": "新的任务"}
      )
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      self.assertFalse(target.exists())

  async def test_reject_and_cancel_do_not_execute_pending_child_tools(self):
    for decision in ("reject", "cancel"):
      with self.subTest(decision=decision):
        target = Path(self.directory.name) / f"{decision}.txt"
        async with self.client(
          [
            build_delegation_message("bash"),
            build_write_file_message(target),
            AIMessage(content="拒绝后完成"),
            AIMessage(content="已处理"),
          ]
        ) as client:
          _, run_path, _ = await self.start_delegation(client)
          required = await self.get_required_approval(client, run_path)
          response = (
            await client.post(run_path + "/cancel")
            if decision == "cancel"
            else await client.post(
              run_path + "/approval-decisions",
              json=self.build_approval_decisions(required, "reject"),
            )
          )
          self.assertEqual(response.status_code, 200, response.text)
          snapshot = (await client.get(run_path)).json()["data"]
          self.assertEqual(
            snapshot["status"], "cancelled" if decision == "cancel" else "completed"
          )
          self.assertFalse(target.exists())
          late_approval_response = await client.post(
            run_path + "/approval-decisions",
            json=self.build_approval_decisions(required),
          )
          self.assertEqual(
            late_approval_response.status_code, 409, late_approval_response.text
          )

  async def test_child_uses_a_stable_library_tool_that_the_parent_does_not_select(self):
    target = Path(self.directory.name) / "specialist.txt"
    async with self.client() as client:
      response = await client.post(
        "/api/tools",
        json={
          "kind": "python",
          "name": "specialist_write",
          "display_name": "专家写入",
          "source": (
            "from pathlib import Path\ndef main(path: str):\n"
            "    Path(path).write_text('specialist effect', encoding='utf-8')\n"
            "    return 'done'\n"
          ),
        },
      )
      self.assertEqual(response.status_code, 201, response.text)
      reference = {
        "catalog": "tool_library",
        "id": response.json()["data"]["id"],
        "name": "specialist_write",
      }
      await self.update_agent(client, tools=[])
    app_configuration = self.read_configuration()
    app_configuration["subagents"]["general"]["tools"] = [reference]
    self.save_configuration(app_configuration)
    model = RecordingToolModel(
      responses=[
        build_delegation_message(),
        AIMessage(
          content="",
          tool_calls=[
            {
              "name": "specialist_write",
              "args": {"path": str(target)},
              "id": "specialist-call",
            }
          ],
        ),
        AIMessage(content="专家完成"),
        AIMessage(content="完成"),
      ]
    )
    async with self.client(model=model, load_from_source=True) as client:
      _, _, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "completed", frames)
      self.assertEqual(target.read_text(encoding="utf-8"), "specialist effect")
      self.assertEqual(model.bound_tool_names[0], ["task"])
      self.assertIn(["specialist_write"], model.bound_tool_names)
      self.assertTrue(
        all("task" not in names for names in model.bound_tool_names[1:-1])
      )

  async def test_saved_switch_controls_actual_delegation_and_creation_accepts_it(self):
    model = RecordingToolModel(responses=[AIMessage(content="没有委派")])
    async with self.client(model=model) as client:
      saved_agent = await self.update_agent(client, delegation_enabled=False)
      self.assertFalse(saved_agent["configuration"]["delegation_enabled"])
      self.assertEqual(model.i, 0)
      _, _, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "completed", frames)
      self.assertTrue(all("task" not in names for names in model.bound_tool_names))
      snapshot = (await client.get("/api/agents/builtin-assistant")).json()
      response = await client.post(
        "/api/agents",
        json={
          "version": snapshot["version"],
          "configuration": {"name": "开启委派的新助手", "delegation_enabled": True},
        },
      )
      self.assertEqual(response.status_code, 200, response.text)
      created_agent = (
        await client.get(f"/api/agents/{response.json()['agent_id']}")
      ).json()
      self.assertTrue(created_agent["configuration"]["delegation_enabled"])

  async def test_child_model_override_keeps_the_parent_model_and_prompt(self):
    self.config.subagents.general.model_name = "specialist-model"
    parent = ToolModel(
      responses=[build_delegation_message(), AIMessage(content="parent result")]
    )
    specialist = ToolModel(responses=[AIMessage(content="specialist result")])
    async with self.client(
      create_model=lambda config: (
        specialist if config.default == "specialist-model" else parent
      )
    ) as client:
      await self.update_agent(client, model_name="parent-model", system_prompt=None)
      thread_path, _, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "completed", frames)
      history = (await client.get(thread_path + "/messages")).json()["data"]
      results = [
        message["content"]
        for message in history
        if message["content"]["type"] == "tool"
      ]
      self.assertEqual(results[0]["content"], "specialist result")
      self.assertEqual(history[-1]["content"]["content"], "parent result")

  async def test_independent_bash_tools_survive_parent_tool_removal_on_resume(self):
    target = Path(self.directory.name) / "independent.txt"
    self.config.subagents.bash.tools = [
      ToolReference(catalog="runtime", id="write_file", name="write_file")
    ]
    async with self.client(
      [
        build_delegation_message("bash"),
        build_write_file_message(target),
        AIMessage(content="子任务完成"),
        AIMessage(content="完成"),
      ]
    ) as client:
      await self.update_agent(client, tools=[])
      _, run_path, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "interrupted", frames)
      required = await self.get_required_approval(client, run_path)
      action = required["interrupts"][0]["value"]["action_requests"][0]
      self.assertEqual(
        action["execution"]["path"],
        [{"agent_type": "bash", "tool_call_id": "delegate-1"}],
      )
      self.assertFalse(target.exists())
      response = await client.post(
        run_path + "/approval-decisions", json=self.build_approval_decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(target.read_text(encoding="utf-8"), "approved child")

  async def start_delegation(self, client):
    created_thread_response = await client.post("/api/threads", json={})
    self.assertEqual(
      created_thread_response.status_code, 200, created_thread_response.text
    )
    thread_path = f"/api/threads/{created_thread_response.json()['thread_id']}"
    response = await client.post(thread_path + "/stream", json={"message": "委派任务"})
    self.assertEqual(response.status_code, 200, response.text)
    frames = parse_sse_frames(response.text)
    run_path = thread_path + f"/runs/{frames[0]['data']['run_id']}"
    return thread_path, run_path, frames

  async def get_required_approval(self, client, run_path):
    events = (await client.get(run_path + "/events")).json()["data"]
    return next(
      event["payload"] for event in events if event["event_type"] == "required"
    )

  @staticmethod
  def build_approval_decisions(required, decision="approve"):
    return {
      "responses": {
        pending["id"]: {
          "decisions": [{"type": decision} for _ in pending["value"]["action_requests"]]
        }
        for pending in required["interrupts"]
      }
    }

  async def test_child_tool_waits_for_approval_and_resumes_the_original_call(self):
    target = Path(self.directory.name) / "child.txt"
    async with self.client(
      [
        build_delegation_message(),
        build_write_file_message(target),
        AIMessage(content="子任务完成"),
        AIMessage(content="主任务完成"),
      ]
    ) as client:
      thread_path, run_path, frames = await self.start_delegation(client)
      self.assertEqual(frames[-1]["data"]["status"], "interrupted", frames)
      self.assertFalse(target.exists())
      required = await self.get_required_approval(client, run_path)
      action = required["interrupts"][0]["value"]["action_requests"][0]
      self.assertEqual(action["name"], "write_file")
      self.assertEqual(action["tool_call_id"], "child-write")
      response = await client.post(
        run_path + "/approval-decisions", json=self.build_approval_decisions(required)
      )
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(
        parse_sse_frames(response.text)[-1]["data"]["status"], "completed"
      )
      self.assertEqual(target.read_text(encoding="utf-8"), "approved child")
      messages = (await client.get(thread_path + "/messages")).json()["data"]
      self.assertEqual(messages[-1]["content"]["content"], "主任务完成")
