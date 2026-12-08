"""HTTP 与普通 Python 入口共享的资源装配。"""

import logging
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from functools import partial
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
from shikigen.persistence.runtime_storage_lock import hold_runtime_storage_lock
from shikigen.runtime.agent_tests import AgentTestService
from shikigen.runtime.agents import AgentService
from shikigen.runtime.lifecycle import ApplicationLifecycle
from shikigen.runtime.run_events import RunEventIngestor
from shikigen.runtime.run_execution import RunExecutionCoordinator
from shikigen.runtime.run_transitions import RunTransitions
from shikigen.runtime.runs import RunService
from shikigen.runtime.threads import ThreadService
from shikigen.tools.catalog import ToolCatalog
from shikigen.tools.tool_library import ToolLibrary
from shikigen.workspace import WorkspaceResources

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
  tool_library: ToolLibrary
  tool_catalog: ToolCatalog
  agent_service: AgentService
  agent_tests: AgentTestService

  async def prepare_startup(self) -> None:
    """启动时校验配置、补齐历史归属并清理工具文件；业务查询不承担这些写入。"""
    try:
      await self.agent_service.get_history_configurations()
    except AgentConfigurationUnavailable:
      logger.warning("agent_configuration_unavailable_at_startup")
    else:
      await self.chat_store.bind_unassigned_threads(BUILTIN_AGENT_ID)
    await self.tool_library.cleanup_unused_python_sources()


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
  tool_library = ToolLibrary(config.source_path)
  catalog_tool_registry = (
    tool_registry
    if tool_registry is not None
    else create_builtin_registry(config.workspace_root)
  )
  tool_catalog = ToolCatalog(catalog_tool_registry, tool_library)
  agent_tests = AgentTestService(config, tool_library)

  async def close_shared_resources():
    await agent_tests.shutdown()
    await tool_library.shutdown()

  lifecycle = ApplicationLifecycle(
    coordinator, background_shutdown=close_shared_resources
  )
  agent_service = AgentService(
    store=AgentStore(config),
    config=config,
    run_agent_factory=partial(
      create_lead_agent,
      tool_library=tool_library,
      checkpointer=checkpointer,
      **({"tool_registry": tool_registry} if tool_registry is not None else {}),
    ),
  )
  return Runtime(
    config=config,
    checkpointer=checkpointer,
    chat_store=chat_store,
    executions=executions,
    lifecycle=lifecycle,
    tool_library=tool_library,
    tool_catalog=tool_catalog,
    agent_service=agent_service,
    agent_tests=agent_tests,
    resources=resources
    if resources is not None
    else WorkspaceResources(config.workspace_root),
    threads=ThreadService(
      store=chat_store, lifecycle=lifecycle, agent_service=agent_service
    ),
    runs=RunService(
      store=chat_store,
      executions=executions,
      lifecycle=lifecycle,
      transitions=transitions,
      coordinator=coordinator,
      agent_service=agent_service,
      checkpointer=checkpointer,
    ),
  )


@asynccontextmanager
async def open_runtime(
  config: AppConfig | None = None,
) -> AsyncGenerator[Runtime]:
  """打开 Runtime 的共享资源，检查待恢复的 Run，退出时释放资源。"""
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
    runtime = assemble_runtime(
      config=app_config,
      chat_store=store,
      checkpointer=checkpointer,
      resources=resources,
    )
    try:
      await runtime.prepare_startup()
      await runtime.runs.recovery.reconcile_all()
      yield runtime
    finally:
      await runtime.lifecycle.shutdown()
