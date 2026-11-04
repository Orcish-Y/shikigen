"""测试显式提供已初始化的配置；产品读取过程不负责生成配置。"""

from shikigen.contracts.agents import (
  BUILTIN_AGENT_ID,
  AgentConfiguration,
  AgentLibraryConfig,
  AgentToolReference,
)
from shikigen.core.tool_assembly import create_builtin_registry


def make_builtin_agent_library() -> AgentLibraryConfig:
  return AgentLibraryConfig(
    agents=[
      AgentConfiguration(
        tools=[
          AgentToolReference(catalog="runtime", id=name, name=name)
          for name in create_builtin_registry().names
        ]
      )
    ],
    default_agent_id=BUILTIN_AGENT_ID,
  )
