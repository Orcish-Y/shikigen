import logging
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain.chat_models import BaseChatModel, init_chat_model
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

from shikigen.app_config import AppConfig, load_app_config
from shikigen.contracts.tool_catalog import ToolReference
from shikigen.core.agent_assembly import RunAgentAssembly, assemble_selected_tools
from shikigen.core.approval import build_approval_middleware
from shikigen.core.context import AgentRunContext
from shikigen.core.model import create_chat_model
from shikigen.core.subagent_capabilities import SubagentTools
from shikigen.core.subagents import build_task_tool
from shikigen.core.tool_assembly import (
  create_agent_tool_registry,
  create_builtin_registry,
)
from shikigen.core.tool_registry import ToolRegistry
from shikigen.middleware.logging_middleware import LoggingMiddleware
from shikigen.middleware.summarization_middleware import (
  ContextCompactionMiddleware,
)
from shikigen.middleware.tool_error_handling_middleware import (
  ToolErrorHandlingMiddleware,
)
from shikigen.tools.tool_library import ToolLibrary

logger = logging.getLogger(__name__)


async def create_lead_agent(
  model: str | BaseChatModel | None = None,  # 显式模型覆盖创建配置
  tool_registry: ToolRegistry | None = None,  # 可选：工具注册表
  # 可选：额外 middleware
  middlewares: list[AgentMiddleware[Any, AgentRunContext]] | None = None,
  system_prompt: str | None = None,  # 可选：系统提示词
  checkpointer: BaseCheckpointSaver | None = None,
  *,
  task_tool_registry: ToolRegistry | None = None,
  config: AppConfig | None = None,
  delegation_enabled: bool = True,
  auto_compaction_enabled: bool = True,
  tool_references: list[ToolReference] | None = None,
  tool_library: ToolLibrary | None = None,
) -> RunAgentAssembly:
  """装配执行图及其工具审批绑定。

  传入 tool_references 时按已保存引用装配，tool_registry 是内置工具来源。
  显式空引用列表表示主 Agent 无选定工具。
  直接调用且省略引用时沿用传入的主、子注册表和中间件，绑定表为空。
  """
  resolved_config = config if config is not None else load_app_config()
  tool_bindings = {}
  subagent_tools = {}
  if tool_references is not None:
    runtime_tool_registry = (
      tool_registry
      if tool_registry is not None
      else create_builtin_registry(resolved_config.workspace_root)
    )
    tool_registry, tool_bindings, subagent_tools = await assemble_selected_tools(
      tool_references,
      runtime_tool_registry=runtime_tool_registry,
      tool_library=tool_library,
      subagent_configurations=resolved_config.subagents if delegation_enabled else None,
    )
    middlewares = [
      build_approval_middleware(tool_registry.names, tool_bindings=tool_bindings),
      *(middlewares or []),
    ]

  agent = await _create_lead_graph(
    config=resolved_config,
    tool_registry=tool_registry,
    middlewares=middlewares,
    checkpointer=checkpointer,
    system_prompt=system_prompt,
    delegation_enabled=delegation_enabled,
    auto_compaction_enabled=auto_compaction_enabled,
    **({"model": model} if model is not None else {}),
    **(
      {"task_tool_registry": task_tool_registry}
      if task_tool_registry is not None
      else {}
    ),
    **({"subagent_tools": subagent_tools} if subagent_tools else {}),
  )
  return RunAgentAssembly(
    agent=agent, tool_bindings=tool_bindings, subagent_tools=subagent_tools
  )


async def _create_lead_graph(
  *,
  config: AppConfig,
  tool_registry: ToolRegistry | None,
  middlewares: list[AgentMiddleware[Any, AgentRunContext]] | None,
  checkpointer: BaseCheckpointSaver | None,
  system_prompt: str | None,
  delegation_enabled: bool,
  auto_compaction_enabled: bool = True,
  model: str | BaseChatModel | None = None,
  task_tool_registry: ToolRegistry | None = None,
  subagent_tools: dict[str, SubagentTools] | None = None,
) -> CompiledStateGraph[Any, AgentRunContext, Any, Any]:
  if model is None:
    model = create_chat_model(config.model)
  elif isinstance(model, str):
    model = init_chat_model(model)
  if tool_registry is None:
    tool_registry = await create_agent_tool_registry(config)
  if task_tool_registry is None:
    task_tool_registry = tool_registry

  tools = tool_registry.list()
  if delegation_enabled:

    def create_subagent_model(agent_type: str):
      model_name = getattr(config.subagents, agent_type).model_name
      return (
        model
        if model_name is None
        else create_chat_model(config.model.model_copy(update={"default": model_name}))
      )

    has_model_overrides = any(
      getattr(config.subagents, agent_type).model_name is not None
      for agent_type in ("general", "bash")
    )
    tools.append(
      build_task_tool(
        model,
        task_tool_registry,
        options={"auto_compaction_enabled": auto_compaction_enabled},
        subagents=config.subagents,
        **({"subagent_tools": subagent_tools} if subagent_tools is not None else {}),
        **(
          {"create_subagent_model": create_subagent_model}
          if has_model_overrides
          else {}
        ),
      )
    )

  agent_middlewares: list[AgentMiddleware[Any, AgentRunContext]] = [
    *(middlewares or []),
    ToolErrorHandlingMiddleware(),
    LoggingMiddleware(),
  ]
  prompt = system_prompt if system_prompt and system_prompt.strip() else None
  summary_middleware = ContextCompactionMiddleware.create_for_model(
    model, prompt, tools, enabled=auto_compaction_enabled
  )
  if summary_middleware is not None:
    agent_middlewares.append(summary_middleware)
  agent = create_agent(
    model=model,
    tools=tools,
    middleware=agent_middlewares,
    context_schema=AgentRunContext,
    checkpointer=checkpointer,
    system_prompt=prompt,
  )

  logger.info(
    "Agent created with model: %s, tools: %s", model, [tool.name for tool in tools]
  )

  return agent
