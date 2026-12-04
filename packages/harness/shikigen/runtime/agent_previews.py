"""从智能体配置和最新工具目录生成列表和详情预览。"""

from shikigen.app_config import ModelConfig
from shikigen.contracts.agents import (
  AgentCatalog,
  AgentConfiguration,
  AgentConfigurationRead,
  AgentDetail,
  AgentPreview,
)
from shikigen.contracts.tool_catalog import ToolCatalogRead, ToolPreview, ToolReference
from shikigen.core.approval import APPROVAL_POLICY
from shikigen.middleware.goal_middleware import DEFAULT_MAX_CONTINUATIONS
from shikigen.persistence.agent_store import AgentLibrarySnapshot
from shikigen.tools.catalog import ToolCatalog


async def _build_previews(
  configurations: list[AgentConfiguration],
  *,
  model_config: ModelConfig,
  tool_catalog: ToolCatalog,
) -> list[AgentPreview]:
  catalog_read = (
    await tool_catalog.list_tools()
    if any(configuration.tools for configuration in configurations)
    else ToolCatalogRead(data=[])
  )
  tool_previews = {(tool.catalog, tool.id): tool for tool in catalog_read.data}

  def get_tool_preview(reference: ToolReference) -> ToolPreview:
    preview = tool_previews.get((reference.catalog, reference.id))
    if preview is not None:
      return preview
    reason = (
      "内置工具不存在；MCP 工具请从工具库选择"
      if reference.catalog == "runtime"
      else catalog_read.unavailable_reason or "工具已删除"
    )
    return ToolPreview(**reference.model_dump(), unavailable_reason=reason)

  return [
    AgentPreview(
      **configuration.model_dump(exclude={"tools", "model_name"}),
      tools=[get_tool_preview(reference) for reference in configuration.tools],
      model_name=configuration.model_name or model_config.default,
      model_provider=model_config.provider,
      approval_tools=sorted(
        tool_name for tool_name, policy in APPROVAL_POLICY.items() if policy
      ),
      goal_max_continuations=DEFAULT_MAX_CONTINUATIONS,
    )
    for configuration in configurations
  ]


async def build_agent_catalog(
  snapshot: AgentLibrarySnapshot,
  *,
  model_config: ModelConfig,
  tool_catalog: ToolCatalog,
) -> AgentCatalog:
  previews = await _build_previews(
    [agent for agent in snapshot.library.agents if not agent.is_deleted],
    model_config=model_config,
    tool_catalog=tool_catalog,
  )
  return AgentCatalog(
    data=previews,
    default_agent_id=snapshot.library.default_agent_id,
    version=snapshot.version,
  )


async def build_agent_detail(
  configuration_read: AgentConfigurationRead,
  *,
  model_config: ModelConfig,
  tool_catalog: ToolCatalog,
) -> AgentDetail:
  (preview,) = await _build_previews(
    [configuration_read.configuration],
    model_config=model_config,
    tool_catalog=tool_catalog,
  )
  return AgentDetail(**configuration_read.model_dump(), preview=preview)
