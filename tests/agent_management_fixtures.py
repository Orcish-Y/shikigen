"""真实智能体 API 的临时配置、Runtime 与可控模型边界。"""

import json
import tempfile
import unittest
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

import httpx
from agent_fixtures import make_builtin_agent_library
from langchain_core.messages import AIMessage
from runtime_fixtures import ToolModel
from shikigen.app_config import AppConfig, McpConfig, ModelConfig, load_app_config

from app.server import create_app


class AgentApiFixture(unittest.IsolatedAsyncioTestCase):
  def setUp(self):
    self.directory = tempfile.TemporaryDirectory()
    self.addCleanup(self.directory.cleanup)
    root = Path(self.directory.name)
    config = AppConfig(
      agent_library=make_builtin_agent_library(),
      model=ModelConfig(default="fixture-model", provider="openai"),
      mcp=McpConfig(),
      workspace_root=str(root),
      storage={"path": str(root / "chat.db")},
    )
    self.config_path = root / "config.json"
    self.config_path.write_text(config.model_dump_json(), encoding="utf-8")
    self.config = load_app_config(self.config_path)

  def read_configuration(self):
    return json.loads(self.config_path.read_text(encoding="utf-8"))

  def save_configuration(self, raw):
    self.config_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

  @asynccontextmanager
  async def client(
    self,
    responses=None,
    *,
    model=None,
    create_model=None,
    load_from_source=False,
    wrap_app=None,
  ):
    chat_model = (
      model
      if model is not None
      else ToolModel(responses=responses or [AIMessage(content="你好，历史仍在。")])
    )
    app = create_app()
    with (
      nullcontext()
      if load_from_source
      else patch(
        "shikigen.runtime.composition.load_app_config", return_value=self.config
      ),
      patch("shikigen.app_config.DEFAULT_CONFIG_PATH", self.config_path),
      patch(
        "shikigen.core.agent.create_chat_model",
        side_effect=create_model if create_model is not None else lambda _: chat_model,
      ),
    ):
      async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
          transport=httpx.ASGITransport(app=wrap_app(app) if wrap_app else app),
          base_url="http://test",
        ) as client,
      ):
        yield client

  async def update_agent(self, client, *, agent_id="builtin-assistant", **changes):
    configuration_snapshot = (await client.get(f"/api/agents/{agent_id}")).json()
    draft = {
      key: value
      for key, value in configuration_snapshot["configuration"].items()
      if key
      in {
        "name",
        "icon",
        "description",
        "system_prompt",
        "model_name",
        "is_enabled",
        "tools",
        "delegation_enabled",
      }
    }
    draft.update(changes)
    response = await client.put(
      f"/api/agents/{agent_id}",
      json={"configuration": draft, "version": configuration_snapshot["version"]},
    )
    self.assertEqual(response.status_code, 200, response.text)
    return response.json()
