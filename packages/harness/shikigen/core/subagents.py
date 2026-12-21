import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Annotated, Any, Literal, TypedDict

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.chat_models import BaseChatModel, init_chat_model
from langchain.messages import HumanMessage
from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool, InjectedToolArg
from langgraph.errors import GraphBubbleUp

from shikigen.app_config import SubagentConfig, SubagentsConfig
from shikigen.core.approval import build_approval_middleware, read_execution_checkpoint
from shikigen.core.context import AgentRunContext, DelegationOrigin
from shikigen.core.execution import SubagentExecutionError
from shikigen.core.subagent_capabilities import SubagentTools
from shikigen.core.tool_registry import ToolRegistry
from shikigen.middleware.summarization_middleware import ContextCompactionMiddleware
from shikigen.middleware.tool_error_handling_middleware import (
  ToolErrorHandlingMiddleware,
)
from shikigen.middleware.tool_exit_middleware import ToolExitMiddleware

logger = logging.getLogger(__name__)


def _select_tools(
  tool_registry: ToolRegistry, config: SubagentConfig, agent_type: str
) -> list[BaseTool]:
  configured_tools = [reference.id for reference in (config.tools or [])]
  configured_tool_names = set(configured_tools) | set(config.disallowed_tools)
  missing_tool_names = configured_tool_names - set(tool_registry.names)
  if missing_tool_names:
    logger.warning(
      "Subagent %s: unavailable tools: %s", agent_type, sorted(missing_tool_names)
    )
  allowed_tool_names = None if config.tools is None else set(configured_tools)
  denied_tool_names = set(config.disallowed_tools) | {"task"}
  selected_tools = [
    tool
    for tool in tool_registry.list()
    if (allowed_tool_names is None or tool.name in allowed_tool_names)
    and tool.name not in denied_tool_names
  ]
  logger.info(
    "Subagent %s tools: %s", agent_type, [tool.name for tool in selected_tools]
  )
  return selected_tools


BASH_AGENT_PROMPT = """\
你是一个专注于工作区文件和命令行任务的子 Agent。主 Agent 会给你一项明确的委派任务，
你只负责完成这项任务，并把结果返回给主 Agent。

工作原则：
- 先检查相关文件、目录和当前状态，再决定要执行的命令；不要凭猜测操作。
- 仅在当前工作区内工作，使用提供的工具读取、搜索、修改文件或执行命令。
- 选择范围最小、可复现的命令；避免破坏性命令，不要删除或覆盖无关内容。
- 尊重工作区中已有的修改，不要擅自还原、重写或整理与任务无关的代码。
- 修改后尽可能运行针对性的检查或测试；如果无法验证，要明确说明原因。
- 遇到缺少信息、工具受限或命令失败时，先做安全的排查，再如实报告阻碍，
  不要伪造结果。

最终回复应简洁说明：完成了什么、涉及哪些文件或命令、验证结果，以及仍存在的风险或阻碍。
不要向最终用户说话，也不要扩展主 Agent 委派任务的范围。
"""


GENERAL_AGENT_PROMPT = """\
你是一个通用任务子 Agent。主 Agent 会给你一项明确的委派任务，你需要独立分析、使用合适的
工具完成任务，并把可靠、可核验的结果返回给主 Agent。

工作原则：
- 紧扣委派任务，先理解目标和已有上下文，再采取行动；不要处理无关事项。
- 按需选择工具并优先核实事实。涉及代码或文件时，先检查现状，修改后尽可能验证。
- 将重要结论建立在工具输出或明确证据上；区分事实、推断和不确定信息。
- 尊重已有文件和修改，不做破坏性操作，不擅自扩大权限、范围或对外产生副作用。
- 遇到信息不足或工具受限时，完成仍可安全完成的部分，并明确报告阻碍；不要猜测或伪造。
- 不要把任务再次委派，也不要等待主 Agent 逐步指导；在现有范围内自主推进到可交付状态。

最终回复应直接给出结论，并简洁说明完成内容、关键证据或验证结果，以及仍存在的风险或阻碍。
不要向最终用户说话；你的回复将由主 Agent 汇总。
"""


class TaskToolOptions(TypedDict, total=False):
  auto_compaction_enabled: bool


def build_task_tool(
  model,
  tool_registry: ToolRegistry,
  *,
  options: TaskToolOptions | None = None,
  subagents: SubagentsConfig | None = None,
  subagent_tools: dict[str, SubagentTools] | None = None,
  create_subagent_model: Callable[[str], str | BaseChatModel] | None = None,
):
  auto_compaction_enabled = (options or {}).get("auto_compaction_enabled", True)
  config = subagents if subagents is not None else SubagentsConfig()
  if subagent_tools is None:
    tools_by_type = {
      "general": _select_tools(tool_registry, config.general, "general"),
      "bash": _select_tools(tool_registry, config.bash, "bash"),
    }
  else:
    tools_by_type = {
      agent_type: capability.tool_registry.list()
      for agent_type, capability in subagent_tools.items()
    }

  def _create_subagent(
    agent_type: Literal["general", "bash"], delegation: DelegationOrigin | None
  ):
    if (
      subagent_tools is not None
      and (error := subagent_tools[agent_type].availability_error) is not None
    ):
      raise error
    if (
      getattr(config, agent_type).model_name is not None
      and create_subagent_model is None
    ):
      raise ValueError("子模型覆盖需要显式提供模型解析能力")
    tools = tools_by_type[agent_type]
    prompt = BASH_AGENT_PROMPT if agent_type == "bash" else GENERAL_AGENT_PROMPT
    available_tool_names_text = ", ".join(tool.name for tool in tools) or "无"
    prompt += (
      f"\n本次实际可用工具：{available_tool_names_text}。\n"
      "类型名称不代表额外权限；仅使用本次提供的工具。"
      "没有工具时只能分析已有信息并回答；无法执行的操作应明确报告。\n"
    )
    bindings = (
      subagent_tools[agent_type].tool_bindings if subagent_tools is not None else None
    )
    subagent_model = (
      create_subagent_model(agent_type) if create_subagent_model is not None else model
    )
    if isinstance(subagent_model, str):
      subagent_model = init_chat_model(subagent_model)
    middlewares: list[AgentMiddleware[Any, AgentRunContext]] = [
      build_approval_middleware(
        [tool.name for tool in tools], tool_bindings=bindings, delegation=delegation
      ),
      ToolErrorHandlingMiddleware(),
      ToolExitMiddleware(),
    ]
    summary_middleware = ContextCompactionMiddleware.create_for_model(
      subagent_model, prompt, tools, enabled=auto_compaction_enabled
    )
    if summary_middleware is not None:
      middlewares.append(summary_middleware)
    return create_agent(
      model=subagent_model,
      tools=tools,
      system_prompt=prompt,
      context_schema=AgentRunContext,
      middleware=middlewares,
    )

  @tool
  async def task(
    description: str,
    agent_type: Literal["general", "bash"] = "general",
    runtime: Annotated[ToolRuntime[AgentRunContext] | None, InjectedToolArg] = None,
  ) -> str:
    """将任务委派给子 Agent，等待执行完成后返回结果。

    Args:
        description: 要执行的子任务描述。越具体越好。
        agent_type: 子 Agent 类型。目前支持 "general"（应用配置的子工具集合）和
          "bash"（工作区任务）；两种类型的实际能力分别由应用配置决定。
    """
    delegation = None
    context = runtime.context if runtime is not None else None
    if runtime is not None and isinstance(context, AgentRunContext):
      if not runtime.tool_call_id:
        raise ValueError("Delegation requires its original tool-call identity")
      if (
        runtime.execution_info is not None
        and runtime.execution_info.thread_id is not None
      ):
        delegation = DelegationOrigin(
          tool_call_id=runtime.tool_call_id,
          agent_type=agent_type,
          parent_checkpoint=read_execution_checkpoint(runtime),
        )
      # 子图共享 Run 身份和模型用量统计，只向主图返回任务结果。
      context = replace(context, append_event=None)
    try:
      sub_agent = _create_subagent(agent_type, delegation)
      result = await sub_agent.ainvoke(
        {"messages": [HumanMessage(content=description)]},
        context=context,
      )
    except GraphBubbleUp:
      raise
    except Exception as error:
      raise SubagentExecutionError(
        f"子智能体 {agent_type} 执行失败：{error}"
      ) from error
    return result["messages"][-1].text

  return task
