"""确定性真实 Agent：运行模型节点、工具和持久化 middleware，不访问网络。"""

from unittest.mock import AsyncMock

from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langchain_core.utils.function_calling import convert_to_openai_tool
from shikigen.core.agent_assembly import RunAgentAssembly
from shikigen.core.context import AgentRunContext
from shikigen.runtime.composition import assemble_runtime


def make_tool_bindings(tools):
  """为测试实际使用的工具生成身份与输入结构。"""
  return {
    selected_tool.name: {
      "tool_reference": {"catalog": "runtime", "id": selected_tool.name},
      "input_schema": convert_to_openai_tool(selected_tool)["function"]["parameters"],
    }
    for selected_tool in tools
  }


def assemble_test_runtime(*, agent, config, chat_store, tool_bindings=None):
  """执行层单元测试在智能体服务边界提供实际可执行的 Agent。"""
  runtime = assemble_runtime(
    config=config,
    chat_store=chat_store,
    checkpointer=getattr(agent, "checkpointer", None),
  )
  runtime.agent_service.create_run_agent = AsyncMock(
    return_value=RunAgentAssembly(
      agent=agent, tool_bindings=tool_bindings if tool_bindings is not None else {}
    )
  )
  return runtime


class ToolModel(FakeMessagesListChatModel):
  def bind_tools(self, tools, **kwargs):
    return self


@tool
def add(a: int, b: int) -> int:
  """Add two integers."""
  return a + b


async def deterministic_agent(
  *,
  config,
  middlewares,
  checkpointer,
  tool_registry,
  system_prompt=None,
  delegation_enabled=True,
  auto_compaction_enabled=True,
  subagent_tools=None,
  tool_call_id="call-1",
):
  model = ToolModel(
    responses=[
      AIMessage(
        content="",
        tool_calls=[{"id": tool_call_id, "name": "add", "args": {"a": 1, "b": 2}}],
      ),
      AIMessage(content="3"),
    ]
  )
  return create_agent(
    model,
    tools=[add],
    middleware=middlewares,
    context_schema=AgentRunContext,
    checkpointer=checkpointer,
  )
