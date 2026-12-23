from __future__ import annotations

import unittest
from tempfile import TemporaryDirectory
from typing import Any, TypedDict
from unittest.mock import AsyncMock, patch

from langchain.agents import create_agent
from langchain.messages import AIMessage, HumanMessage
from langchain.tools import ToolRuntime, tool
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field
from shikigen import create_lead_agent
from shikigen.app_config import AppConfig, McpConfig, ModelConfig
from shikigen.checkpoint.json_checkpointer import JsonCheckpointer
from shikigen.core.context import AgentRunContext
from shikigen.core.execution import SubagentExecutionError
from shikigen.core.subagents import build_task_tool
from shikigen.core.tool_assembly import create_builtin_registry
from shikigen.core.tool_registry import ToolRegistry


class LeadAgentTestOptions(TypedDict, total=False):
  task_tool_registry: ToolRegistry | None
  checkpointer: None


class ToolAwareFakeChatModel(FakeMessagesListChatModel):
  bound_tool_names: list[str] = Field(default_factory=list)

  def bind_tools(
    self,
    tools,
    *,
    tool_choice=None,
    **kwargs: Any,
  ) -> ToolAwareFakeChatModel:
    self.bound_tool_names = [tool.name for tool in tools]
    return self


class TaskToolTests(unittest.IsolatedAsyncioTestCase):
  def setUp(self):
    self.app_config = AppConfig(model=ModelConfig(), mcp=McpConfig())

  async def test_child_can_discuss_compact_in_an_assignment(self):
    model = ToolAwareFakeChatModel(responses=[AIMessage(content="task result")])
    task = build_task_tool(model, ToolRegistry())
    self.assertEqual(
      await task.ainvoke({"description": "解释 /compact 的用法"}), "task result"
    )

  async def test_child_budget_uses_its_own_model_and_defaults_to_enabled(self):
    parent = ToolAwareFakeChatModel(responses=[])
    for agent_type in ("general", "bash"):
      for options, limit, should_block in (
        (None, 80, True),
        ({}, 80, True),
        ({"auto_compaction_enabled": False}, 80, False),
        ({"auto_compaction_enabled": True}, None, False),
      ):
        with self.subTest(agent_type=agent_type, options=options, limit=limit):
          child = ToolAwareFakeChatModel(
            responses=[AIMessage(content="done")],
            profile={"max_input_tokens": limit} if limit else None,
          )
          task = build_task_tool(
            parent,
            create_builtin_registry(),
            create_subagent_model=lambda _, model=child: model,
            **({"options": options} if options is not None else {}),
          )
          request = {"description": "inspect", "agent_type": agent_type}
          if should_block:
            # 任务原文很短，子图系统指令和工具定义已经超过输入上限。
            with self.assertRaisesRegex(SubagentExecutionError, "上下文超限"):
              await task.ainvoke(request)
          else:
            self.assertEqual(await task.ainvoke(request), "done")

  async def test_single_oversized_child_tool_result_stops_before_next_model_call(self):
    @tool
    async def lookup() -> str:
      """Return a result that cannot be split."""
      return "x" * 5000

    child = ToolAwareFakeChatModel(
      profile={"max_input_tokens": 1000},
      responses=[
        AIMessage(content="", tool_calls=[{"id": "one", "name": "lookup", "args": {}}]),
        AIMessage(content="unexpected"),
      ],
    )
    task = build_task_tool(child, ToolRegistry().register(lookup))
    with self.assertRaisesRegex(SubagentExecutionError, "上下文超限"):
      await task.ainvoke({"description": "inspect"})
    self.assertEqual(child.i, 1)

  async def test_parallel_tasks_keep_run_identity_without_parent_event_writer(self):
    child_contexts = []

    @tool(return_direct=True)
    async def inspect_context(runtime: ToolRuntime[AgentRunContext]) -> str:
      """检查本次委派的运行上下文。"""
      child_contexts.append(runtime.context)
      return "inspected"

    child = ToolAwareFakeChatModel(
      responses=[
        AIMessage(
          content="",
          tool_calls=[{"id": "inspect", "name": "inspect_context", "args": {}}],
        )
      ]
    )
    parent = ToolAwareFakeChatModel(
      responses=[
        AIMessage(
          content="",
          tool_calls=[
            {"id": key, "name": "task", "args": {"description": key}}
            for key in ("left", "right")
          ],
        ),
        AIMessage(content="done"),
      ]
    )
    graph = create_agent(
      parent,
      tools=[build_task_tool(child, ToolRegistry().register(inspect_context))],
      context_schema=AgentRunContext,
    )
    append_event = AsyncMock()
    context = AgentRunContext("thread", "run", append_event=append_event)
    await graph.ainvoke({"messages": [HumanMessage("delegate")]}, context=context)
    self.assertEqual(child_contexts, [AgentRunContext("thread", "run")] * 2)
    self.assertIs(context.append_event, append_event)

  async def test_delegation_uses_configured_child_tools(self) -> None:
    for mode in ("omitted", "none", "filtered", "empty"):
      for agent_type in ("general", "bash"):
        with self.subTest(mode=mode, agent_type=agent_type):
          registry = create_builtin_registry()
          original_names = registry.names
          kwargs: LeadAgentTestOptions = {}
          expected = set(original_names)
          if mode == "none":
            kwargs["task_tool_registry"] = None
          elif mode == "filtered":
            child_registry = registry.excluding({"bash", "write_file"})
            kwargs["task_tool_registry"] = child_registry
            expected = set(child_registry.names)
          elif mode == "empty":
            kwargs["task_tool_registry"] = ToolRegistry()
            expected = set()
          if agent_type == "bash":
            expected &= {"bash", "read_file", "write_file", "list_dir", "grep"}
          model = ToolAwareFakeChatModel(
            responses=[
              AIMessage(
                content="",
                tool_calls=[
                  {
                    "name": "task",
                    "args": {"description": "inspect", "agent_type": agent_type},
                    "id": "delegation",
                  }
                ],
              ),
              AIMessage(content="child result"),
              AIMessage(content="done"),
            ]
          )
          assembly = await create_lead_agent(
            model, config=self.app_config, tool_registry=registry, **kwargs
          )
          agent = assembly.agent
          with patch(
            "shikigen.core.subagents.create_agent", wraps=create_agent
          ) as create_child:
            result = await agent.ainvoke(
              {"messages": [HumanMessage(content="delegate inspection")]}
            )

          create_child.assert_called_once()
          child_args = create_child.call_args.kwargs
          self.assertEqual({tool.name for tool in child_args["tools"]}, expected)
          available = ", ".join(tool.name for tool in child_args["tools"]) or "无"
          self.assertIn(f"本次实际可用工具：{available}。", child_args["system_prompt"])
          self.assertEqual(set(model.bound_tool_names), set(original_names) | {"task"})
          self.assertEqual(registry.names, original_names)
          self.assertEqual(result["messages"][-1].text, "done")

  async def test_lead_agent_runs_without_checkpoint_or_thread_id(self) -> None:
    cases: tuple[LeadAgentTestOptions, ...] = ({}, {"checkpointer": None})
    for kwargs in cases:
      with self.subTest(kwargs=kwargs):
        model = ToolAwareFakeChatModel(responses=[AIMessage(content="done")])
        assembly = await create_lead_agent(model, config=self.app_config, **kwargs)
        agent = assembly.agent

        self.assertIsNone(agent.checkpointer)
        result = await agent.ainvoke(
          {"messages": [HumanMessage(content="hello")]},
        )

        self.assertEqual(result["messages"][-1].text, "done")

  async def test_explicit_json_checkpoint_restores_conversation(self) -> None:
    with TemporaryDirectory() as directory:
      saver = JsonCheckpointer(base_dir=directory)
      model = ToolAwareFakeChatModel(responses=[AIMessage(content="first reply")])
      assembly = await create_lead_agent(
        model, config=self.app_config, checkpointer=saver
      )
      agent = assembly.agent
      self.assertIs(agent.checkpointer, saver)
      config = {"configurable": {"thread_id": "explicit-json"}}
      await agent.ainvoke(
        {"messages": [HumanMessage(content="first question")]}, config=config
      )

      restored_assembly = await create_lead_agent(
        ToolAwareFakeChatModel(responses=[AIMessage(content="second reply")]),
        config=self.app_config,
        checkpointer=JsonCheckpointer(base_dir=directory),
      )
      result = await restored_assembly.agent.ainvoke(
        {"messages": [HumanMessage(content="second question")]}, config=config
      )

      self.assertEqual(
        [message.text for message in result["messages"]],
        ["first question", "first reply", "second question", "second reply"],
      )

  async def test_rejects_an_unknown_agent_type(self) -> None:
    model = ToolAwareFakeChatModel(responses=[AIMessage(content="done")])
    task = build_task_tool(model, create_builtin_registry())

    with self.assertRaises(ValueError):
      await task.ainvoke({"description": "inspect the workspace", "agent_type": "typo"})

  async def test_returns_text_from_structured_model_content(self) -> None:
    model = ToolAwareFakeChatModel(
      responses=[AIMessage(content=[{"type": "text", "text": "done"}])]
    )
    task = build_task_tool(model, create_builtin_registry())

    result = await task.ainvoke({"description": "inspect the workspace"})

    self.assertEqual(result, "done")

  async def test_bash_agent_only_receives_workspace_tools(self) -> None:
    model = ToolAwareFakeChatModel(responses=[AIMessage(content="done")])
    task = build_task_tool(model, create_builtin_registry())

    await task.ainvoke({"description": "inspect the workspace", "agent_type": "bash"})

    self.assertEqual(
      set(model.bound_tool_names),
      {"bash", "read_file", "write_file", "list_dir", "grep"},
    )

  async def test_lead_agent_can_delegate_to_the_task_tool(self) -> None:
    model = ToolAwareFakeChatModel(
      responses=[
        AIMessage(
          content="",
          tool_calls=[
            {
              "name": "task",
              "args": {
                "description": "write and run hello.py",
                "agent_type": "bash",
              },
              "id": "task-call",
            }
          ],
        ),
        AIMessage(content="hello.py prints hello"),
        AIMessage(content="The delegated task completed."),
      ]
    )
    assembly = await create_lead_agent(
      model, config=self.app_config, checkpointer=InMemorySaver()
    )

    result = await assembly.agent.ainvoke(
      {"messages": [HumanMessage(content="write and run hello.py")]},
      config={"configurable": {"thread_id": "task-tool-test"}},
    )

    self.assertEqual(result["messages"][-1].text, "The delegated task completed.")
