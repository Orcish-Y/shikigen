"""单次装配结果保留执行图与实际工具绑定，不启动模型或工具。"""

import unittest
from unittest.mock import AsyncMock, Mock, sentinel

from langchain_core.tools import tool
from langchain_core.utils.function_calling import convert_to_openai_tool
from shikigen.app_config import AppConfig, McpConfig, ModelConfig
from shikigen.contracts.agents import AgentConfiguration
from shikigen.contracts.tool_catalog import ToolReference
from shikigen.core.tool_registry import ToolRegistry
from shikigen.persistence.agent_store import AgentStore
from shikigen.runtime.agents import AgentService, RunAgentAssembly
from shikigen.tools.catalog import ToolCatalog


class RunAgentAssemblyTests(unittest.IsolatedAsyncioTestCase):
  async def test_returns_factory_agent_and_exact_bindings_without_executing_tools(self):
    invocations = []

    @tool
    def write_file(path: str) -> str:
      """Record an approved path."""
      invocations.append(path)
      return path

    tool_registry = ToolRegistry()
    tool_registry.register(write_file)
    config = AppConfig(model=ModelConfig(default="global-model"), mcp=McpConfig())
    factory = AsyncMock(return_value=sentinel.agent)
    agents = AgentService(
      AgentStore(config),
      config,
      tool_registry,
      tool_catalog=Mock(spec=ToolCatalog),
      graph_factory=factory,
    )
    configuration = AgentConfiguration(
      tools=[ToolReference(catalog="runtime", id="write_file", name="write_file")],
      model_name="selected-model",
      system_prompt="本次指令",
      delegation_enabled=False,
    )
    assembly = await agents.create_run_agent(configuration)

    self.assertIsInstance(assembly, RunAgentAssembly)
    self.assertIs(assembly.agent, sentinel.agent)
    self.assertEqual(
      assembly.tool_bindings,
      {
        "write_file": {
          "tool_reference": {"catalog": "runtime", "id": "write_file"},
          "input_schema": convert_to_openai_tool(write_file)["function"]["parameters"],
        }
      },
    )
    factory.assert_awaited_once()
    options = factory.call_args.kwargs
    self.assertIs(options["tool_registry"].tools["write_file"], write_file)
    self.assertEqual(options["config"].model.default, "selected-model")
    self.assertEqual(options["system_prompt"], "本次指令")
    self.assertFalse(options["delegation_enabled"])
    self.assertEqual(invocations, [])

  async def test_empty_selection_returns_empty_bindings_and_no_default_tools(self):
    config = AppConfig(model=ModelConfig(), mcp=McpConfig())
    factory = AsyncMock(return_value=sentinel.agent)
    agents = AgentService(
      AgentStore(config),
      config,
      tool_catalog=Mock(spec=ToolCatalog),
      graph_factory=factory,
    )

    assembly = await agents.create_run_agent(AgentConfiguration(tools=[]))

    self.assertIs(assembly.agent, sentinel.agent)
    self.assertEqual(assembly.tool_bindings, {})
    self.assertEqual(factory.call_args.kwargs["tool_registry"].names, [])
