"""通过装配后的主图验证触发时机、完整输入和整轮保留。"""

import asyncio
import unittest
from itertools import chain
from unittest.mock import AsyncMock, patch

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import tool
from langchain_deepseek import ChatDeepSeek
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from runtime_fixtures import ToolModel
from shikigen.app_config import AppConfig, McpConfig, ModelConfig
from shikigen.contracts.messages import ChatCommand, is_summary_message
from shikigen.core.agent import create_lead_agent
from shikigen.core.approval import build_approval_middleware
from shikigen.core.context import AgentRunContext
from shikigen.core.tool_registry import ToolRegistry
from shikigen.middleware.summarization_middleware import ContextCompactionMiddleware


def build_history():
  return [
    message
    for i in range(11)
    for message in (
      HumanMessage(content="old " * 250 if i == 0 else f"question {i}"),
      AIMessage(content=f"reply {i}"),
    )
  ] + [HumanMessage(content="current")]


def compact_context(instructions: str = "") -> AgentRunContext:
  return AgentRunContext("thread", "run", command=ChatCommand("compact", instructions))


class CompactionGraphTests(unittest.IsolatedAsyncioTestCase):
  async def test_only_manual_command_enters_compaction_below_threshold(self):
    graph = await self.build_graph(10000, [AIMessage(content="chat")])
    history = build_history()[:-1]
    with patch.object(
      ContextCompactionMiddleware, "_compact", return_value=None
    ) as compact:
      await graph.ainvoke({"messages": history})
      compact.assert_not_awaited()
      await graph.ainvoke({"messages": history}, context=compact_context())
      compact.assert_awaited_once()
      self.assertTrue(compact.await_args.kwargs["is_manual"])

  async def test_empty_and_unchanged_manual_commands_never_produce_chat(self):
    graph = await self.build_graph(None, [AIMessage(content="large " * 5000)])
    empty = await graph.ainvoke({"messages": []}, context=compact_context())
    self.assertEqual(empty["messages"], [])
    history = build_history()[:-1]
    unchanged = await graph.ainvoke({"messages": history}, context=compact_context())
    self.assertEqual(unchanged["messages"], history)
    for text in ["/compact", "/compactly", "解释一下 /compact"]:
      graph = await self.build_graph(None, [AIMessage(content="chat")])
      reply = await graph.ainvoke({"messages": [HumanMessage(content=text)]})
      self.assertEqual([m.text for m in reply["messages"]], [text, "chat"])

  async def test_nonpositive_input_budget_still_blocks_normal_chat(self):
    class ReservedModel(ToolModel):
      max_tokens: int = 8192

    for window in (8192, 4096):
      with self.subTest(window=window):
        model = ReservedModel(
          profile={"context_window": window},
          responses=[AIMessage(content="unexpected")],
        )
        assembly = await create_lead_agent(
          model,
          ToolRegistry(),
          config=AppConfig(model=ModelConfig(), mcp=McpConfig()),
          delegation_enabled=False,
        )
        with self.assertRaisesRegex(ValueError, "上下文超限"):
          await assembly.agent.ainvoke({"messages": [HumanMessage(content="hi")]})

  async def test_manual_failure_never_falls_through_to_chat(self):
    for reply, expected_error_pattern in [
      (AIMessage(content=" "), "摘要为空"),
      (
        AIMessage(content="partial", response_metadata={"finish_reason": "length"}),
        "摘要被截断",
      ),
    ]:
      with self.subTest(expected_error_pattern=expected_error_pattern):
        graph = await self.build_graph(None, [reply])
        with self.assertRaisesRegex(ValueError, expected_error_pattern):
          await graph.ainvoke(
            {"messages": build_history()[:-1]}, context=compact_context()
          )
    graph = await self.build_graph(None, [])
    with self.assertRaisesRegex(ValueError, "32768"):
      await graph.ainvoke(
        {"messages": build_history()}, context=compact_context("x" * 150000)
      )

  async def test_manual_command_summarizes_once_and_ends_without_chat(self):
    for limit, enabled in [(None, True), (10000, False), (10000, True)]:
      with self.subTest(limit=limit, enabled=enabled):
        graph = await self.build_graph(
          limit,
          [AIMessage(content="summary"), AIMessage(content="unexpected")],
          auto_compaction_enabled=enabled,
        )
        history = build_history()[:-1]
        result = await graph.ainvoke(
          {"messages": history}, context=compact_context("重点保留 {审批}")
        )
        messages = result["messages"]
        self.assertTrue(is_summary_message(messages[0]))
        self.assertIn("summary", messages[0].text)
        self.assertEqual(messages[1:], history[-20:])

  async def test_parallel_children_and_parent_compact_only_their_own_messages(self):
    child_inputs = []

    @tool
    async def read_file(path: str) -> str:
      """Read one task-specific result."""
      return path * 400 if path.endswith("large") else path

    class ChildModel(ToolModel):
      def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        child_inputs.append(messages)
        if len(messages) == 1:
          label = "left" if "left-large" in messages[0].text else "right"
          reply = AIMessage(content=f"private-{label}")
        elif is_summary_message(messages[1]):
          reply = AIMessage(content=messages[2].text + "-done " + "x" * 1900)
        else:
          label = messages[1].text
          paths = (
            [f"{label}-large"]
            if len(messages) == 2
            else [f"{label}-{i}" for i in range(19)]
          )
          reply = AIMessage(
            content="",
            tool_calls=[
              {"id": path, "name": "read_file", "args": {"path": path}}
              for path in paths
            ],
          )
        return ChatResult(generations=[ChatGeneration(message=reply)])

    for second_type in ("general", "bash"):
      with self.subTest(second_type=second_type):
        child_inputs.clear()
        calls = [
          {
            "id": label,
            "name": "task",
            "args": {"description": label, "agent_type": agent_type},
          }
          for label, agent_type in (("left", "general"), ("right", second_type))
        ]
        parent = ToolModel(
          profile={"max_input_tokens": 2400},
          responses=[
            AIMessage(content="", tool_calls=calls),
            AIMessage(content="parent summary"),
            AIMessage(content="done"),
          ],
        )
        child = ChildModel(responses=[], profile={"max_input_tokens": 1900})
        config = AppConfig(model=ModelConfig(), mcp=McpConfig())
        config.subagents.general.model_name = config.subagents.bash.model_name = "child"
        saver = InMemorySaver()
        with patch("shikigen.core.agent.create_chat_model", return_value=child):
          assembly = await create_lead_agent(
            parent,
            ToolRegistry(),
            task_tool_registry=ToolRegistry().register(read_file),
            config=config,
            checkpointer=saver,
          )
          history = build_history()
          history[0] = HumanMessage("prior " * 870)
          append_event = AsyncMock()
          result = await assembly.agent.ainvoke(
            {"messages": history},
            config={"configurable": {"thread_id": "thread"}},
            context=AgentRunContext("thread", "run", append_event=append_event),
          )
        self.assertEqual(result["messages"][-1].text, "done")
        self.assertIn("parent summary", result["messages"][0].text)
        self.assertNotIn("private-", str(result["messages"]))
        self.assertEqual(append_event.await_count, 2)
        self.assertEqual(len(child_inputs), 8)
        snapshots = {}
        async for snapshot in saver.alist(None):
          namespace = snapshot.config["configurable"]["checkpoint_ns"]
          messages = snapshot.checkpoint["channel_values"].get("messages", [])
          if namespace and messages and is_summary_message(messages[0]):
            snapshots[namespace] = messages
        self.assertEqual(len(snapshots), 2)
        self.assertCountEqual(
          [batch[1].text for batch in snapshots.values()], ["left", "right"]
        )
        for batch in snapshots.values():
          label = batch[1].text
          self.assertIn(f"private-{label}", batch[0].text)
          self.assertEqual(
            [m.text for m in batch[3:22]], [f"{label}-{i}" for i in range(19)]
          )
          self.assertNotIn("right" if label == "left" else "left", str(batch))

  async def build_graph(
    self,
    input_token_limit,
    responses,
    *,
    tools=(),
    prompt=None,
    auto_compaction_enabled=True,
    delegation_enabled=False,
  ):
    model = ToolModel(
      responses=responses,
      profile={"max_input_tokens": input_token_limit} if input_token_limit else None,
    )
    assembly = await create_lead_agent(
      model,
      tool_registry=ToolRegistry().register_many(list(tools)),
      config=AppConfig(model=ModelConfig(), mcp=McpConfig()),
      delegation_enabled=delegation_enabled,
      auto_compaction_enabled=auto_compaction_enabled,
      system_prompt=prompt,
    )
    return assembly.agent

  async def test_exact_threshold_counts_prompt_and_task_and_ignores_previous_usage(
    self,
  ):
    messages = build_history()
    messages[-2].usage_metadata = {
      "total_tokens": 99999,
      "input_tokens": 99998,
      "output_tokens": 1,
    }
    prompt = "system instructions "

    with patch("shikigen.core.agent.create_agent", wraps=create_agent) as factory:
      await self.build_graph(None, [], delegation_enabled=True)
      tools = factory.call_args.kwargs["tools"]
      self.assertEqual([t.name for t in tools], ["task"])
    while (
      tokens := count_tokens_approximately(
        [SystemMessage(content=prompt), *messages], tools=tools
      )
    ) % 4:
      prompt += "abcd"
    limit_at_threshold = tokens * 5 // 4
    for input_token_limit, auto_compaction_enabled, should_compact in [
      (limit_at_threshold, True, True),
      (limit_at_threshold + 1, True, False),
      (limit_at_threshold, False, False),
      (None, True, False),
    ]:
      with self.subTest(
        input_token_limit=input_token_limit,
        auto_compaction_enabled=auto_compaction_enabled,
      ):
        graph = await self.build_graph(
          input_token_limit,
          [AIMessage(content="brief"), AIMessage(content="answer")],
          prompt=prompt,
          auto_compaction_enabled=auto_compaction_enabled,
          delegation_enabled=True,
        )
        self.assertIn(
          "ContextCompactionMiddleware.before_model", graph.get_graph().nodes
        )
        result = await graph.ainvoke({"messages": messages})
        self.assertEqual(is_summary_message(result["messages"][0]), should_compact)
        self.assertEqual(
          result["messages"][-1].text, "answer" if should_compact else "brief"
        )

  async def test_parallel_tool_results_trigger_next_check_and_preserve_current_run(
    self,
  ):
    calls = []

    @tool
    def lookup(key: str) -> str:
      """Look up a long result."""
      calls.append(key)
      return key * 800

    request = AIMessage(
      content="",
      tool_calls=[
        {"name": "lookup", "args": {"key": key}, "id": key} for key in ["a", "b"]
      ],
    )
    graph = await self.build_graph(
      1000,
      [request, AIMessage(content="brief"), AIMessage(content="answer")],
      tools=[lookup],
    )
    result = (await graph.ainvoke({"messages": build_history()}))["messages"]
    self.assertCountEqual(calls, ["a", "b"])
    self.assertTrue(is_summary_message(result[0]))
    self.assertEqual(
      [m.type for m in result[-5:]], ["human", "ai", "tool", "tool", "ai"]
    )
    self.assertEqual(result[-5].text, "current")
    self.assertEqual(result[-4].tool_calls, request.tool_calls)
    self.assertCountEqual([m.tool_call_id for m in result[-3:-1]], ["a", "b"])
    self.assertEqual(result[-1].text, "answer")

  async def test_pending_tool_call_does_not_block_compaction_of_older_turns(self):
    request = AIMessage(
      content="", tool_calls=[{"name": "lookup", "id": "pending", "args": {}}]
    )
    messages = [*build_history(), request]
    graph = await self.build_graph(
      count_tokens_approximately(messages),
      [AIMessage(content="brief"), AIMessage(content="answer")],
    )
    result = (await graph.ainvoke({"messages": messages}))["messages"]
    self.assertTrue(is_summary_message(result[0]))
    self.assertEqual(result[-3:-1], messages[-2:])
    self.assertEqual(result[-1].text, "answer")

  async def test_long_turn_preserves_parallel_group_and_summarizes_twice(self):
    requests = []

    class RecordingModel(ToolModel):
      def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        requests.append(messages)
        return super()._generate(messages, stop, run_manager, **kwargs)

    def make_tool_group(i):
      ids = ["7", "parallel"] if i == 7 else [str(i)]
      return [
        AIMessage(
          id=f"ai-{i}",
          content="",
          tool_calls=[{"name": "lookup", "id": key, "args": {}} for key in ids],
          additional_kwargs={"reasoning_content": f"reasoning-{i}"},
        ),
        *[ToolMessage(content=f"result-{key} " * 30, tool_call_id=key) for key in ids],
      ]

    @tool
    def lookup() -> str:
      """Read the next result."""
      return "result-17 " * 170

    user_request = HumanMessage(content="只检查权限", id="task")
    groups = [make_tool_group(i) for i in range(1, 17)]
    initial_messages = [user_request, *chain.from_iterable(groups)]
    model = RecordingModel(
      profile={"max_input_tokens": count_tokens_approximately(initial_messages) - 1},
      responses=[
        AIMessage(content="summary A"),
        AIMessage(
          content="", id="next", tool_calls=[{"name": "lookup", "id": "17", "args": {}}]
        ),
        AIMessage(content="summary B"),
        AIMessage(content="done"),
      ],
    )
    graph = (
      await create_lead_agent(
        model,
        ToolRegistry().register(lookup),
        config=AppConfig(model=ModelConfig(), mcp=McpConfig()),
        delegation_enabled=False,
      )
    ).agent
    result = await graph.ainvoke({"messages": initial_messages})
    self.assertIn("只检查权限", requests[0][0].text)
    self.assertIn("result-6", requests[0][0].text)
    self.assertNotIn("result-7", requests[0][0].text)
    self.assertEqual(requests[1][1:], [user_request, *chain.from_iterable(groups[6:])])
    self.assertEqual(
      requests[1][2].additional_kwargs["reasoning_content"], "reasoning-7"
    )
    self.assertEqual(len(requests), 4)
    self.assertIn("summary A", requests[2][0].text)
    self.assertIn("result-7", requests[2][0].text)
    self.assertIn("result-parallel", requests[2][0].text)
    self.assertNotIn("result-6 ", requests[2][0].text)
    self.assertEqual(sum(map(is_summary_message, result["messages"])), 1)
    self.assertIn("summary B", requests[3][0].text)
    self.assertEqual(requests[3][1:4], [user_request, *groups[7]])
    self.assertEqual(requests[3][-1].tool_call_id, "17")
    self.assertEqual(len(requests[3]), 22)

  async def test_incomplete_parallel_group_stays_with_following_messages(self):
    def make_tool_request(*ids):
      return AIMessage(
        content="",
        tool_calls=[{"name": "lookup", "id": key, "args": {}} for key in ids],
      )

    user_request = HumanMessage(content="current")
    incomplete_group = [
      make_tool_request("a", "b"),
      ToolMessage(content="a", tool_call_id="a"),
    ]
    recent_messages = [
      message
      for i in range(10)
      for message in (
        make_tool_request(str(i)),
        ToolMessage(content="ok", tool_call_id=str(i)),
      )
    ]
    messages = [
      user_request,
      make_tool_request("old"),
      ToolMessage(content="x" * 2000, tool_call_id="old"),
      *incomplete_group,
      *recent_messages,
    ]
    graph = await self.build_graph(
      count_tokens_approximately(messages),
      [AIMessage(content="brief"), AIMessage(content="done")],
    )
    result = (await graph.ainvoke({"messages": messages}))["messages"]
    self.assertTrue(is_summary_message(result[0]))
    self.assertEqual(result[1:-1], [user_request, *incomplete_group, *recent_messages])

  async def test_no_safe_cut_and_overflow(self):
    summary = HumanMessage(
      content="earlier", additional_kwargs={"lc_source": "summarization"}
    )
    user_request = HumanMessage(content="current")
    tools = [
      message
      for i in range(5)
      for message in (
        AIMessage(
          content="", tool_calls=[{"name": "lookup", "id": str(i), "args": {}}]
        ),
        ToolMessage(content="ok", tool_call_id=str(i)),
      )
    ]
    for messages in (
      [summary, user_request, *tools],
      [user_request],
    ):
      tokens = count_tokens_approximately(messages)
      graph = await self.build_graph(
        tokens, [AIMessage(content="answer"), AIMessage(content="unexpected")]
      )
      result = await graph.ainvoke({"messages": messages})
      self.assertEqual(result["messages"][-1].text, "answer")
      self.assertEqual(len(result["messages"]), len(messages) + 1)
    graph = await self.build_graph(12, [AIMessage(content="unexpected")])
    with self.assertRaisesRegex(ValueError, "上下文超限"):
      await graph.ainvoke({"messages": [user_request, *tools]})

  async def test_deepseek_budget_counts_reasoning_and_chinese_tool_results(self):
    @tool
    def lookup() -> str:
      """Read a result."""
      return "result"

    model = ChatDeepSeek(
      model="deepseek-v4-flash",
      api_key="test",
      base_url="https://api.deepseek.com",
      max_tokens=2400,
      max_retries=0,
      profile={"max_input_tokens": 9600},
    )
    graph = (
      await create_lead_agent(
        model,
        ToolRegistry().register(lookup),
        delegation_enabled=False,
        config=AppConfig(model=ModelConfig(), mcp=McpConfig()),
      )
    ).agent
    # 真实 DeepSeek 对第二个样本报告约 1 万输入 token，高于 7200 的测试预算。
    for reasoning, output in [("x" * 30000, "done"), ("", "普通观测值正常。" * 1910)]:
      messages = [
        HumanMessage(content="查询"),
        AIMessage(
          content="",
          tool_calls=[{"name": "lookup", "id": "c", "args": {}}],
          additional_kwargs={"reasoning_content": reasoning},
        ),
        ToolMessage(content=output, tool_call_id="c"),
      ]
      with (
        self.subTest(output_size=len(output)),
        patch("httpx.AsyncClient.send", side_effect=AssertionError("超限请求不应发送")),
        self.assertRaisesRegex(ValueError, "上下文超限"),
      ):
        await graph.ainvoke({"messages": messages})

  async def test_approval_resumes_before_tool_result_triggers_compaction(self):
    calls = []

    @tool
    def write_file() -> str:
      """Record approval and return a long result."""
      calls.append("write")
      return "x" * 1600

    model = ToolModel(
      profile={"max_input_tokens": 1000},
      responses=[
        AIMessage(
          content="", tool_calls=[{"id": "c", "name": "write_file", "args": {}}]
        ),
        AIMessage(content="brief"),
        AIMessage(content="answer"),
      ],
    )
    assembly = await create_lead_agent(
      model,
      ToolRegistry().register(write_file),
      config=AppConfig(model=ModelConfig(), mcp=McpConfig()),
      delegation_enabled=False,
      checkpointer=InMemorySaver(),
      middlewares=[build_approval_middleware(["write_file"])],
    )
    graph = assembly.agent
    config = {"configurable": {"thread_id": "t"}}
    pause_state = await graph.ainvoke({"messages": build_history()}, config)
    self.assertTrue(pause_state["__interrupt__"])
    self.assertFalse(is_summary_message(pause_state["messages"][0]))
    self.assertEqual(calls, [])
    result = await graph.ainvoke(
      Command(resume={"decisions": [{"type": "approve"}]}), config
    )
    self.assertEqual(calls, ["write"])
    self.assertTrue(is_summary_message(result["messages"][0]))
    self.assertEqual(
      [m.type for m in result["messages"][-4:]], ["human", "ai", "tool", "ai"]
    )
    self.assertEqual(result["messages"][-1].text, "answer")

  async def test_direct_graph_rejects_truncated_summary(self):
    graph = await self.build_graph(
      480,
      [
        AIMessage(content="unfinished", response_metadata={"finish_reason": "length"}),
        AIMessage(content="answer"),
      ],
    )
    result = await graph.ainvoke({"messages": build_history()})
    self.assertFalse(is_summary_message(result["messages"][0]))

  async def test_unanswered_question_alone_is_not_a_completed_turn(self):
    messages = build_history()
    del messages[1]
    graph = await self.build_graph(
      480, [AIMessage(content="answer"), AIMessage(content="unexpected")]
    )
    result = await graph.ainvoke({"messages": messages})
    self.assertEqual(result["messages"][-1].text, "answer")
    self.assertFalse(is_summary_message(result["messages"][0]))

  async def test_failed_start_never_creates_an_orphan_result(self):
    append_event = AsyncMock(side_effect=OSError("write failed"))
    graph = await self.build_graph(480, [])
    with self.assertRaisesRegex(OSError, "write failed"):
      await graph.ainvoke(
        {"messages": build_history()},
        context=AgentRunContext("t", "r", append_event=append_event),
      )
    append_event.assert_awaited_once()
    self.assertEqual(
      append_event.await_args_list[-1].kwargs["event_type"], "compaction_started"
    )

  async def test_failed_result_write_propagates_without_reclassifying_summary(self):
    append_event = AsyncMock(side_effect=[1, OSError("write failed")])
    graph = await self.build_graph(480, [AIMessage(content=" ")])
    with self.assertRaisesRegex(OSError, "write failed"):
      await graph.ainvoke(
        {"messages": build_history()},
        context=AgentRunContext("t", "r", append_event=append_event),
      )
    self.assertEqual(append_event.await_count, 2)
    self.assertEqual(
      append_event.await_args_list[-1].kwargs["content"]["reason"], "摘要为空"
    )

  async def test_second_summary_includes_previous_summary_and_next_old_turn(self):
    prompts = []

    class RecordingModel(ToolModel):
      def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        prompts.append(messages)
        return super()._generate(messages, stop, run_manager, **kwargs)

    messages = build_history()
    messages[2].content = "second turn " * 80
    model = RecordingModel(
      profile={"max_input_tokens": 510},
      responses=[
        AIMessage(content="first summary"),
        AIMessage(content="first answer"),
        AIMessage(content="second summary"),
        AIMessage(content="second answer"),
      ],
    )
    graph = (
      await create_lead_agent(
        model,
        ToolRegistry(),
        config=AppConfig(model=ModelConfig(), mcp=McpConfig()),
        delegation_enabled=False,
      )
    ).agent
    first = await graph.ainvoke({"messages": messages})
    second = await graph.ainvoke(
      {"messages": [*first["messages"], HumanMessage(content="next question " * 10)]}
    )
    self.assertEqual(len(prompts), 4)
    self.assertIn("first summary", prompts[2][0].text)
    self.assertIn("second turn", prompts[2][0].text)
    self.assertNotIn("old old", prompts[2][0].text)
    self.assertEqual(sum(map(is_summary_message, second["messages"])), 1)
    self.assertIn("second summary", second["messages"][0].text)

  async def test_failed_cancellation_event_preserves_cancellation(self):
    append_event = AsyncMock(side_effect=[1, OSError("cannot record cancellation")])
    graph = await self.build_graph(480, [])
    module = "shikigen.middleware.summarization_middleware"
    started = asyncio.Event()

    async def wait_for_cancellation(*args):
      started.set()
      await asyncio.Event().wait()

    with (
      patch(
        f"{module}.ContextCompactionMiddleware._acreate_summary", wait_for_cancellation
      ),
      self.assertLogs(module, level="ERROR") as logs,
    ):
      task = asyncio.create_task(
        graph.ainvoke(
          {"messages": build_history()},
          context=AgentRunContext("t", "r", append_event=append_event),
        )
      )
      try:
        await asyncio.wait_for(started.wait(), 5)
      finally:
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
          await task
    self.assertIn("cannot record cancellation", logs.output[0])
    self.assertEqual(append_event.await_count, 2)
    self.assertEqual(
      append_event.await_args_list[-1].kwargs["content"]["reason"], "压缩已取消"
    )
