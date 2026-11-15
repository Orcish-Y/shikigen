"""HTTP 与普通 Python 入口共享的资源装配。"""

import logging
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from langgraph.checkpoint.base import BaseCheckpointSaver

from shikigen.app_config import AppConfig, load_app_config
from shikigen.checkpoint import make_checkpointer
from shikigen.contracts.agents import BUILTIN_AGENT_ID, AgentConfigurationUnavailable
from shikigen.core.agent import create_lead_agent
from shikigen.core.execution import ExecutionRegistry
from shikigen.core.tool_assembly import create_builtin_registry
from shikigen.core.tool_registry import ToolRegistry
from shikigen.persistence.agent_store import AgentStore
from shikigen.persistence.chat_store import ChatStore, open_chat_store
from shikigen.runtime.agents import AgentService
from shikigen.runtime.lifecycle import ApplicationLifecycle
from shikigen.runtime.run_events import RunEventIngestor
from shikigen.runtime.run_execution import RunExecutionCoordinator
from shikigen.runtime.runs import RunService, RunTransitions
from shikigen.runtime.runtime_storage_lock import hold_runtime_storage_lock
from shikigen.runtime.threads import ThreadService
from shikigen.runtime.workspace_resources import WorkspaceResources
from shikigen.tools.catalog import ToolCatalog
from shikigen.tools.tool_library import ToolLibrary

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Runtime:
  """运行配置与已装配依赖；业务操作和生命周期由对应模块负责。"""

  config: AppConfig
  checkpointer: BaseCheckpointSaver | None
  chat_store: ChatStore
  executions: ExecutionRegistry
  lifecycle: ApplicationLifecycle
  threads: ThreadService
  runs: RunService
  resources: WorkspaceResources
  tools: ToolLibrary
  tool_catalog: ToolCatalog
  agents: AgentService

  async def prepare_startup(self) -> None:
    """启动时校验配置、补齐历史归属并清理工具文件；业务查询不承担这些写入。"""
    try:
      await self.agents.get_history_configurations()
    except AgentConfigurationUnavailable:
      logger.warning("agent_configuration_unavailable_at_startup")
    else:
      await self.chat_store.bind_unassigned_threads(BUILTIN_AGENT_ID)
    await self.tools.cleanup_unused_python_sources()


def assemble_runtime(
  *,
  config: AppConfig,
  chat_store: ChatStore,
  checkpointer: BaseCheckpointSaver | None = None,
  resources: WorkspaceResources | None = None,
  tool_registry: ToolRegistry | None = None,
) -> Runtime:
  """同步装配依赖；启动处理由 prepare_startup 执行，调用者负责释放资源。"""
  executions = ExecutionRegistry()
  ingestor = RunEventIngestor(chat_store, executions)
  transitions = RunTransitions(chat_store, message_ingestor=ingestor)
  coordinator = RunExecutionCoordinator(
    executions, transitions, ingestor, store=chat_store, checkpointer=checkpointer
  )
  tools = ToolLibrary(config.source_path)
  tool_registry = (
    tool_registry
    if tool_registry is not None
    else create_builtin_registry(config.workspace_root)
  )
  tool_catalog = ToolCatalog(tool_registry, tools)
  lifecycle = ApplicationLifecycle(coordinator, background_shutdown=tools.shutdown)
  agents = AgentService(
    AgentStore(config),
    config,
    tool_registry=tool_registry,
    tool_library=tools,
    tool_catalog=tool_catalog,
    graph_factory=create_lead_agent,
    checkpointer=checkpointer,
  )
  return Runtime(
    config=config,
    checkpointer=checkpointer,
    chat_store=chat_store,
    executions=executions,
    lifecycle=lifecycle,
    tools=tools,
    tool_catalog=tool_catalog,
    agents=agents,
    resources=resources
    if resources is not None
    else WorkspaceResources(config.workspace_root),
    threads=ThreadService(store=chat_store, lifecycle=lifecycle, agents=agents),
    runs=RunService(
      store=chat_store,
      executions=executions,
      lifecycle=lifecycle,
      transitions=transitions,
      coordinator=coordinator,
      agents=agents,
      checkpointer=checkpointer,
    ),
  )


@asynccontextmanager
async def open_runtime(
  config: AppConfig | None = None,
) -> AsyncGenerator[Runtime]:
  """使用项目 Agent 工厂装配工具、审批和 Runtime，并管理资源生命周期。"""
  app_config = (
    config if config is not None else load_app_config(defer_library_validation=True)
  )
  async with AsyncExitStack() as stack:
    app_config = stack.enter_context(hold_runtime_storage_lock(app_config))
    resources = WorkspaceResources(app_config.workspace_root)
    app_config = app_config.model_copy(update={"workspace_root": str(resources.root)})
    store = await stack.enter_async_context(
      open_chat_store(Path(app_config.storage.path).expanduser())
    )
    checkpointer = await stack.enter_async_context(make_checkpointer(app_config))
    tool_registry = create_builtin_registry(app_config.workspace_root)
    runtime = assemble_runtime(
      config=app_config,
      chat_store=store,
      checkpointer=checkpointer,
      resources=resources,
      tool_registry=tool_registry,
    )
    try:
      await runtime.prepare_startup()
      await runtime.runs.recovery.reconcile_all()
      yield runtime
    finally:
      await runtime.lifecycle.shutdown()
