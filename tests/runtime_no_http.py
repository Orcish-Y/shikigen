"""由 test_runtime 在独立进程中运行，先阻断 HTTP 导入，再装配真实资源。"""

import asyncio
import importlib.abc
import sys
from pathlib import Path
from unittest.mock import patch

from agent_fixtures import make_builtin_agent_library


class NoHttp(importlib.abc.MetaPathFinder):
  def find_spec(self, fullname, path=None, target=None):
    if any(
      fullname == name or fullname.startswith(name + ".") for name in ("fastapi", "app")
    ):
      raise AssertionError(f"HTTP dependency imported: {fullname}")


sys.meta_path.insert(0, NoHttp())

from langchain.agents import create_agent  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from runtime_fixtures import ToolModel, deterministic_agent  # noqa: E402
from shikigen.app_config import AppConfig, McpConfig, ModelConfig  # noqa: E402
from shikigen.core.context import AgentRunContext  # noqa: E402
from shikigen.runtime import open_runtime  # noqa: E402


async def main():
  path = sys.argv[1]
  config = AppConfig(
    agent_library=make_builtin_agent_library(),
    model=ModelConfig(),
    mcp=McpConfig(),
    storage={"path": path},
  )
  with patch("shikigen.runtime.composition.create_lead_agent", new=deterministic_agent):
    async with open_runtime(config) as runtime:
      thread = await runtime.threads.create_thread()
      execution = await runtime.runs.start_run(thread, "1 + 2")
      subscription = execution.stream.subscribe()
      await subscription.aclose()
      observation = await runtime.runs.observe_run(thread, execution.run_id)
      async for _ in observation:
        pass
      result = await runtime.runs.wait_run(execution)
      assert result["status"] == "completed", result
      assert result["usage"]["calls"] == 2, result
      assert result["usage_pending"] is False, result
      messages = await runtime.runs.list_run_messages(thread, execution.run_id)
      assert [m["content"]["type"] for m in messages] == ["human", "ai", "tool", "ai"]
      assert messages[-1]["content"]["content"] == "3"
      assert runtime.executions.get(thread, execution.run_id) is None
  with patch("shikigen.runtime.composition.create_lead_agent", new=deterministic_agent):
    async with open_runtime(config) as runtime:
      observation = await runtime.runs.observe_run(thread, execution.run_id)
      facts = [event.data async for event in observation]
      assert facts == await runtime.runs.list_run_events(thread, execution.run_id)
      assert await runtime.runs.read_run(thread, execution.run_id) == result
      assert await runtime.runs.list_run_messages(thread, execution.run_id) == messages
  effect_path = Path(path).with_name("approved-effect.txt")
  model = ToolModel(
    responses=[
      AIMessage(
        content="",
        tool_calls=[
          {
            "id": "approved-write",
            "name": "write_file",
            "args": {"path": str(effect_path), "content": "approved"},
          }
        ],
      ),
      AIMessage(id="approved", content="approved"),
    ]
  )

  @tool
  def write_file(path: str, content: str) -> str:
    """Record an approved effect without importing an HTTP application."""
    Path(path).write_text(content)
    return "written"

  async def approval_agent(*, checkpointer, middlewares, **kwargs):
    # 使用项目审批 middleware 保存工具身份，而非手写不完整的 interrupt。
    return create_agent(
      model,
      tools=[write_file],
      middleware=middlewares,
      context_schema=AgentRunContext,
      checkpointer=checkpointer,
    )

  # 关闭全部资源后，重新装配相同 Graph，从 SQLite 中的准确暂停位置恢复。
  with patch("shikigen.runtime.composition.create_lead_agent", new=approval_agent):
    async with open_runtime(config) as runtime:
      thread = await runtime.threads.create_thread()
      execution = await runtime.runs.start_run(thread, "approval")
      assert (await runtime.runs.wait_run(execution))["status"] == "interrupted"
      facts = await runtime.runs.list_run_events(thread, execution.run_id)
      pending = facts[-2]["content"]["interrupts"]
  with patch("shikigen.runtime.composition.create_lead_agent", new=approval_agent):
    async with open_runtime(config) as runtime:
      resumed = await runtime.runs.resume_run(
        thread,
        execution.run_id,
        {item["id"]: {"decisions": [{"type": "approve"}]} for item in pending},
      )
      assert resumed.run_id == execution.run_id
      result = await runtime.runs.wait_run(resumed)
      assert result["status"] == "completed"
      assert result["usage"] is not None and not result["usage_pending"]
      messages = await runtime.runs.list_run_messages(thread, resumed.run_id)
      assert [m["content"]["type"] for m in messages] == ["human", "ai", "tool", "ai"]
      assert messages[0]["content"]["content"] == "approval"
      assert messages[-1]["content"]["content"] == "approved"
      assert effect_path.read_text() == "approved"
  with patch("shikigen.runtime.composition.create_lead_agent", new=approval_agent):
    async with open_runtime(config) as runtime:
      thread = await runtime.threads.create_thread()
      paused = await runtime.runs.start_run(thread, "cancel approval")
      assert (await runtime.runs.wait_run(paused))["status"] == "interrupted"
      cancelled = await runtime.runs.cancel_run(thread, paused.run_id)
      assert cancelled["status"] == "cancelled"
      observation = await runtime.runs.observe_run(thread, paused.run_id)
      facts = [e.data async for e in observation]
      assert [e["event_type"] for e in facts[-2:]] == [
        "approval_invalidated",
        "run_cancelled",
      ]
  assert not any(
    name == "app" or name.startswith(("app.", "fastapi")) for name in sys.modules
  )
  print("NO_HTTP_RUNTIME_OK")


if __name__ == "__main__":
  asyncio.run(main())
