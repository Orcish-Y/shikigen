import unittest
from unittest.mock import patch

from langchain_core.tools import StructuredTool
from pydantic import ValidationError
from shikigen.app_config import AppConfig, McpConfig, ModelConfig
from shikigen.contracts.agents import AgentToolReference
from shikigen.contracts.tool_classification import ToolClassification
from shikigen.core.tool_assembly import create_agent_tool_registry
from shikigen.core.tool_registry import ToolRegistry


def create_test_tool(tool_name: str):
  return StructuredTool.from_function(
    func=lambda: "result", name=tool_name, description="Classification fixture"
  )


class ToolClassificationTests(unittest.TestCase):
  def test_tags_are_normalized_without_changing_execution_kind(self):
    classification = ToolClassification(kind="http", tags=[" mcp ", "搜索", "mcp"])
    self.assertEqual(classification.kind, "http")
    self.assertEqual(classification.tags, ["mcp", "搜索"])
    for tags in ([" "], [1], "搜索"):
      with self.subTest(tags=tags), self.assertRaises(ValidationError):
        ToolClassification.model_validate({"kind": "http", "tags": tags})
    with self.assertRaises(ValidationError):
      ToolClassification.model_validate({"kind": ["http", "mcp"]})

  def test_legacy_sources_become_runtime_references_without_copying_metadata(self):
    for source in ("builtin", "configured_mcp"):
      reference = AgentToolReference.model_validate(
        {"source": source, "id": "stable-tool", "name": "call_tool"}
      )
      self.assertEqual(
        reference.model_dump(),
        {"catalog": "runtime", "id": "stable-tool", "name": "call_tool"},
      )
    for extra in ({"kind": "mcp"}, {"tags": ["搜索"]}, {"source": "builtin"}):
      with self.subTest(extra=extra), self.assertRaises(ValidationError):
        AgentToolReference.model_validate(
          {"catalog": "tool_library", "id": "tool-id", "name": "call_tool", **extra}
        )
    with self.assertRaises(ValidationError):
      AgentToolReference.model_validate(
        {"source": ["builtin"], "id": "tool-id", "name": "call_tool"}
      )

  def test_filtering_and_duplicate_registration_preserve_tool_classification(self):
    first = create_test_tool("first")
    second = create_test_tool("second")
    tool_registry = ToolRegistry().register_many(
      [first, second], tool_kind="mcp", tool_tags=iter(["搜索"])
    )
    with self.assertLogs("shikigen.core.tool_registry", level="WARNING"):
      tool_registry.register(create_test_tool("first"), tool_tags=["其他"])
    filtered_registry = tool_registry.excluding(["second"])
    self.assertIs(filtered_registry.tools["first"], first)
    for registry in (tool_registry, filtered_registry):
      classification = registry.get_classification("first")
      self.assertEqual(classification.kind, "mcp")
      self.assertEqual(classification.tags, ["搜索"])
      classification.tags.append("本地修改")
      self.assertEqual(registry.get_classification("first").tags, ["搜索"])
    self.assertEqual(tool_registry.get_classification("second").tags, ["搜索"])


class AssembledToolClassificationTests(unittest.IsolatedAsyncioTestCase):
  async def test_mcp_classification_is_supplied_by_assembly_not_tool_names(self):
    remote_tool = create_test_tool("looks_like_a_local_function")
    with patch(
      "shikigen.core.tool_assembly.load_mcp_tools", return_value=[remote_tool]
    ):
      tool_registry = await create_agent_tool_registry(
        AppConfig(model=ModelConfig(), mcp=McpConfig())
      )
    self.assertEqual(tool_registry.get_classification(remote_tool.name).kind, "mcp")
    self.assertEqual(tool_registry.get_classification("read_file").kind, "native")
    self.assertEqual(tool_registry.get_classification("read_file").tags, ["文件"])
