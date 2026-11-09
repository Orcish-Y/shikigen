"""统一工具目录与工具库管理列表通过各自公开入口查询。"""

from agent_management_fixtures import AgentApiFixture


class ToolCatalogApiTests(AgentApiFixture):
  async def test_catalog_includes_builtins_while_library_keeps_definitions(self):
    async with self.client() as client:
      created = await client.post(
        "/api/tools",
        json={
          "kind": "python",
          "name": "calculate_catalog",
          "display_name": "目录计算",
          "tags": ["计算"],
          "source": "def main(count: int): return count * 2\n",
        },
      )
      self.assertEqual(created.status_code, 201, created.text)
      tool_id = created.json()["data"]["id"]
      catalog = await client.get("/api/tools")
      self.assertEqual(catalog.status_code, 200, catalog.text)
      self.assertEqual(catalog.headers["Cache-Control"], "no-store")
      entries = {(tool["catalog"], tool["id"]): tool for tool in catalog.json()["data"]}
      self.assertEqual(entries[("runtime", "add")]["kind"], "native")
      selected = entries[("tool_library", tool_id)]
      self.assertEqual(selected["display_name"], "目录计算")
      self.assertEqual(selected["tags"], ["计算"])
      self.assertIsNone(selected["unavailable_reason"])
      self.assertNotIn("code_path", selected)
      self.assertNotIn("input_schema", selected)
      self.assertNotIn("version", catalog.json())
      self.assertIsNone(catalog.json()["unavailable_reason"])

      library = await client.get("/api/tools/library")
      self.assertEqual(library.status_code, 200, library.text)
      self.assertEqual(library.headers["Cache-Control"], "no-store")
      self.assertEqual([tool["id"] for tool in library.json()["data"]], [tool_id])
      self.assertIn("input_schema", library.json()["data"][0])
      self.assertIn("code_path", library.json()["data"][0])
      self.assertTrue(library.json()["version"])
      self.assertIn("add", library.json()["reserved_names"])
      self.assertEqual((await client.get(f"/api/tools/{tool_id}")).status_code, 200)

  async def test_disabled_tools_remain_visible_with_unavailable_reason(self):
    async with self.client() as client:
      created = await client.post(
        "/api/tools",
        json={
          "kind": "http",
          "name": "disabled_catalog_tool",
          "display_name": "已停用工具",
          "url": "https://example.com",
          "enabled": False,
          "auth": [{"id": "token", "kind": "bearer", "value": "catalog-secret"}],
        },
      )
      self.assertEqual(created.status_code, 201, created.text)
      tool_id = created.json()["data"]["id"]
      response = await client.get("/api/tools")
      self.assertEqual(response.status_code, 200, response.text)
      tool = next(tool for tool in response.json()["data"] if tool["id"] == tool_id)
      self.assertEqual(tool["unavailable_reason"], "工具已停用")
      self.assertNotIn("catalog-secret", response.text)

  async def test_invalid_library_retains_builtins_and_reports_library_failure(self):
    async with self.client() as client:
      configuration = self.read_configuration()
      configuration["tool_library"] = {"tools": "invalid"}
      self.save_configuration(configuration)
      response = await client.get("/api/tools")
      self.assertEqual(response.status_code, 200, response.text)
      self.assertEqual(response.headers["Cache-Control"], "no-store")
      self.assertTrue(response.json()["data"])
      self.assertTrue(
        all(tool["catalog"] == "runtime" for tool in response.json()["data"])
      )
      self.assertEqual(response.json()["unavailable_reason"], "工具库暂不可读，请重试")
      library = await client.get("/api/tools/library")
      self.assertEqual(library.status_code, 503, library.text)
      self.assertEqual(library.headers["Cache-Control"], "no-store")
