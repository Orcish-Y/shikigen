"""单次装配结果保留执行图与实际工具绑定，不启动模型或工具。"""

import unittest
from functools import partial
from unittest.mock import AsyncMock, patch, sentinel

from langchain_core.tools import tool
from langchain_core.utils.function_calling import convert_to_openai_tool
from shikigen.app_config import (
  AppConfig,
  McpConfig,
  ModelConfig,
  SubagentConfig,
  SubagentsConfig,
)
from shikigen.contracts.agents import AgentConfiguration, AgentRunConfiguration
from shikigen.contracts.tool_catalog import ToolReference
from shikigen.core.agent import create_lead_agent
from shikigen.core.agent_assembly import RunAgentAssembly
from shikigen.core.tool_registry import ToolRegistry
from shikigen.persistence.agent_store import AgentStore
from shikigen.runtime.agents import AgentService


class RunAgentAssemblyTests(unittest.IsolatedAsyncioTestCase):
  async def test_explicit_child_references_exclude_runtime_task_before_assembly(self):
    config = AppConfig(
      model=ModelConfig(),
      mcp=McpConfig(),
      subagents=SubagentsConfig(
        general=SubagentConfig(
          tools=[
            ToolReference(catalog="runtime", id="read_file", name="read_file"),
            ToolReference(catalog="runtime", id="task", name="task"),
          ]
        ),
        bash=SubagentConfig(tools=[]),
      ),
    )
    agent_service = AgentService(
      AgentStore(config),
      config,
      run_agent_factory=create_lead_agent,
    )

    with patch(
      "shikigen.core.agent._create_lead_graph", return_value=sentinel.agent
    ) as create_graph:
      assembly = await agent_service.create_run_agent(
        AgentRunConfiguration.from_configuration(
          AgentConfiguration(tools=[], delegation_enabled=True)
        )
      )

    assembly.require_available_subagents()
    self.assertEqual(
      assembly.subagent_tools["general"].tool_registry.names, ["read_file"]
    )
    self.assertEqual(
      assembly.subagent_tools["general"].tool_bindings["read_file"]["tool_reference"],
      {"catalog": "runtime", "id": "read_file"},
    )
    self.assertEqual(assembly.subagent_tools["bash"].tool_registry.names, [])
    self.assertEqual(assembly.subagent_tools["bash"].tool_bindings, {})
    self.assertEqual(create_graph.call_args.kwargs["tool_registry"].names, [])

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
    factory = AsyncMock(wraps=partial(create_lead_agent, tool_registry=tool_registry))
    agent_service = AgentService(
      AgentStore(config),
      config,
      run_agent_factory=factory,
    )
    configuration = AgentConfiguration(
      tools=[ToolReference(catalog="runtime", id="write_file", name="write_file")],
      model_name="selected-model",
      system_prompt="本次指令",
      delegation_enabled=False,
    )
    with patch(
      "shikigen.core.agent._create_lead_graph", return_value=sentinel.agent
    ) as create_graph:
      assembly = await agent_service.create_run_agent(
        AgentRunConfiguration.from_configuration(configuration)
      )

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
    self.assertIs(
      create_graph.call_args.kwargs["tool_registry"].tools["write_file"], write_file
    )
    self.assertEqual(options["tool_references"], configuration.tools)
    self.assertEqual(options["config"].model.default, "selected-model")
    self.assertEqual(options["system_prompt"], "本次指令")
    self.assertFalse(options["delegation_enabled"])
    self.assertEqual(invocations, [])

  async def test_empty_selection_returns_empty_bindings_and_no_default_tools(self):
    config = AppConfig(model=ModelConfig(), mcp=McpConfig())
    agent_service = AgentService(
      AgentStore(config),
      config,
      run_agent_factory=create_lead_agent,
    )

    with patch(
      "shikigen.core.agent._create_lead_graph", return_value=sentinel.agent
    ) as create_graph:
      assembly = await agent_service.create_run_agent(
        AgentRunConfiguration.from_configuration(AgentConfiguration(tools=[]))
      )

    self.assertIs(assembly.agent, sentinel.agent)
    self.assertEqual(assembly.tool_bindings, {})
    self.assertEqual(create_graph.call_args.kwargs["tool_registry"].names, [])
