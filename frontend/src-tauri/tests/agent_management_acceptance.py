"""票据 01：真实 WebView 浏览智能体，再返回旧会话继续对话。"""

import base64
import json
import unittest

from client_acceptance import ClientAcceptance
from responsive_navigation_acceptance import ResponsiveNavigationAcceptance
from tool_library_acceptance import ToolLibraryWindowAcceptance
from window_acceptance import REPO, wait_until


class AgentManagementAcceptance(ToolLibraryWindowAcceptance):
  artifact_root = REPO / ".scratch/agent-management/verification/native"
  resize_window = ResponsiveNavigationAcceptance.resize_window
  select_thread = ClientAcceptance.select_thread
  set_draft = ClientAcceptance.set_draft

  def setUp(self):
    super().setUp()
    entry = self.root / "app/desktop.py"
    source = entry.read_text(encoding="utf-8")
    assemble_agent = "return await deterministic_agent(**kwargs)"
    self.assertIn(assemble_agent, source)
    # The two turns share a checkpoint. Each model call needs its own ID.
    entry.write_text(
      "from uuid import uuid4\n"
      + source.replace(
        assemble_agent,
        "return await deterministic_agent(tool_call_id=uuid4().hex, **kwargs)",
      ),
      encoding="utf-8",
    )

  def measure_layout(self):
    return self.evaluate("""(() => {
      const preview=document.querySelector('[aria-label="智能体预览"]');
      const library=document.querySelector('[aria-label="智能体列表"]');
      const rect=element=>element ? {width:element.getBoundingClientRect().width,
        height:element.getBoundingClientRect().height,
        visible:!!element.getClientRects().length} : null;
      return {width:innerWidth,height:innerHeight,
        overflow:document.documentElement.scrollWidth>innerWidth,
        preview:rect(preview),library:rect(library)};
    })()""")

  def test_browse_saved_builtin_and_return_to_existing_conversation(self):
    host = self.launch()
    self.connect()
    base = self.state("ready")["base_url"]
    wait_until(lambda: self.evaluate("Boolean(document.querySelector('.app'))"))
    self.resize_window(host, 1280, 800)
    thread_id = self.client.post(base + "/api/threads").json()["thread_id"]
    response = self.client.post(
      base + f"/api/threads/{thread_id}/stream",
      json={"message": "验收旧会话"},
      timeout=30,
    )
    self.assertEqual(response.status_code, 200)
    self.call("Page.reload")
    self.select_thread(thread_id)
    wait_until(lambda: "验收旧会话" in self.body())
    self.set_draft("管理页往返保留的消息草稿")
    self.click("智能体")
    wait_until(
      lambda: self.evaluate(
        "document.querySelector('[aria-label=\"智能体预览\"] h1')"
        "?.textContent==='内置助手'"
      )
    )
    self.assertNotIn(
      "工作目录",
      self.evaluate("document.querySelector('[aria-label=\"智能体预览\"]').innerText"),
    )
    self.assertEqual(
      self.client.get(base + "/api/threads?limit=20").json()["data"][0]["agent_id"],
      "builtin-assistant",
    )
    observations = []
    for width, height in ((1280, 800), (1440, 900), (1280, 600), (390, 844)):
      metrics = self.resize_window(host, width, height)
      self.assertFalse(metrics["overflow"], metrics)
      if width < 768:
        self.assertTrue(metrics["preview"]["visible"], metrics)
        self.assertFalse(metrics["library"]["visible"], metrics)
        self.evaluate(
          "document.querySelector('[aria-label=\"返回智能体列表\"]').click()"
        )
        wait_until(lambda: self.measure_layout()["library"]["visible"])
        self.evaluate(
          "document.querySelector('[aria-label=\"已保存智能体\"] button').click()"
        )
        wait_until(lambda: self.measure_layout()["preview"]["visible"])
        self.assertFalse(self.measure_layout()["library"]["visible"])
      else:
        self.assertTrue(metrics["library"]["visible"], metrics)
        self.assertAlmostEqual(metrics["library"]["width"], 280, delta=1)
        self.assertTrue(metrics["preview"]["visible"])
      observations.append(self.measure_layout())
      screenshot = self.call("Page.captureScreenshot", format="png")["data"]
      (self.artifacts / f"{width}x{height}.png").write_bytes(
        base64.b64decode(screenshot)
      )
      if width < 768:
        self.evaluate(
          "document.querySelector('[aria-label=\"返回智能体列表\"]').click()"
        )
    self.resize_window(host, 1280, 800)
    self.click("对话")
    self.assertEqual(
      self.evaluate("document.getElementById('message-draft').value"),
      "管理页往返保留的消息草稿",
    )
    self.assertIn("验收旧会话", self.body())
    self.assertTrue(
      self.evaluate(
        "Boolean(document.querySelector('[aria-label=\"所属智能体：内置助手\"]'))"
      )
    )
    self.click("发送")
    wait_until(
      lambda: (
        "管理页往返保留的消息草稿"
        in self.evaluate("document.querySelector('.timeline').innerText")
      )
    )
    wait_until(
      lambda: (
        self.client.get(base + "/api/threads?limit=20").json()["data"][0]["run_status"]
        == "completed"
      )
    )
    self.record(thread_id=thread_id, layouts=observations, body=self.body())
    (self.artifacts / "layouts.json").write_text(
      json.dumps(observations, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
  unittest.main()
