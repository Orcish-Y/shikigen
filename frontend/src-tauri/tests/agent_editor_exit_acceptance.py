"""真实桌面宿主的草稿测试、托盘恢复和退出确认。"""

import base64
import json
import unittest

import win32con
import win32gui
from tool_library_acceptance import ToolLibraryWindowAcceptance
from window_acceptance import REPO, wait_until


class DraftTestWindowAcceptance(ToolLibraryWindowAcceptance):
  def setUp(self):
    super().setUp()
    self.fixture.config["workspace_root"] = str(self.root)
    self.fixture.write_config()
    entry = self.root / "app/desktop.py"
    source = entry.read_text(encoding="utf-8")
    original_graph_patch = (
      'with patch("shikigen.core.agent._create_lead_graph", new=agent):'
    )
    self.assertIn(original_graph_patch, source)
    entry.write_text(
      source.replace(
        original_graph_patch,
        """import asyncio
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from runtime_fixtures import ToolModel

class ExitAcceptanceModel(ToolModel):
    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if messages[-1].type == "tool":
            response = AIMessage(content="恢复后的审批已执行")
            return ChatResult(generations=[ChatGeneration(message=response)])
        pathlib.Path("test-model-started").touch()
        while not pathlib.Path("allow-test-approval").exists():
            await asyncio.sleep(0.05)
        filename = (
            "restored-approval-report.txt"
            if messages[-1].content == "请写入草稿测试报告"
            else "draft-test-report.txt"
        )
        message = AIMessage(content="", tool_calls=[{
            "name": "write_file", "id": filename.removesuffix(".txt"), "args": {
                "path": filename, "content": "approved in WebView",
            },
        }])
        return ChatResult(generations=[ChatGeneration(message=message)])

with patch(
    "shikigen.core.agent.create_chat_model",
    side_effect=lambda _: ExitAcceptanceModel(responses=[]),
):""",
      ),
      encoding="utf-8",
    )

  def capture(self, filename):
    image = self.call("Page.captureScreenshot", format="png")["data"]
    (self.artifacts / filename).write_bytes(base64.b64decode(image))

  def click_test_entry(self):
    wait_until(
      lambda: self.evaluate("""(() => {
      const button = document.querySelector('[aria-label="打开智能体测试"]');
      if (!button || button.disabled) return false;
      button.click();
      return true;
    })()""")
    )


class AgentEditorExitAcceptance(DraftTestWindowAcceptance):
  artifact_root = REPO / ".scratch/agent-management/verification/11-final/native"

  def start_draft_test(self):
    self.click("智能体")
    self.click("新建智能体")
    wait_until(
      lambda: self.evaluate("""(() => {
        const input = document.querySelector('input[aria-label="名称"]');
        if (!input || input.disabled) return false;
        input.select();
        return true;
      })()""")
    )
    self.call("Input.insertText", text="托盘退出验收草稿")
    self.click("选择工具")
    wait_until(
      lambda: self.evaluate("""(() => {
      const row = [...document.querySelectorAll('dialog[open] label')]
        .find(label => label.querySelector('code')?.textContent === 'write_file');
      if (!row) return false;
      row.querySelector('input').click();
      return true;
    })()""")
    )
    self.click("完成选择")
    self.click_test_entry()
    input_selector = 'textarea[aria-label="消息草稿"]'
    wait_until(
      lambda: self.evaluate(
        f"Boolean(document.querySelector({json.dumps(input_selector)}))"
      )
    )
    self.evaluate(f"document.querySelector({json.dumps(input_selector)}).focus()")
    self.call("Input.insertText", text="请写入草稿测试报告")
    self.click("发送")
    wait_until(lambda: (self.root / "test-model-started").exists())
    self.evaluate(f"document.querySelector({json.dumps(input_selector)}).focus()")
    self.call("Input.insertText", text="下次发送的草稿")
    return input_selector

  def assert_minimize_preserves_test(self, window, input_selector):
    win32gui.ShowWindow(window, win32con.SW_MINIMIZE)
    wait_until(lambda: win32gui.IsIconic(window))
    win32gui.ShowWindow(window, win32con.SW_RESTORE)
    wait_until(lambda: not win32gui.IsIconic(window))
    self.assertIn("测试运行中", self.body())
    self.assertEqual(
      self.evaluate(f"document.querySelector({json.dumps(input_selector)}).value"),
      "下次发送的草稿",
    )

  def test_tray_and_minimize_preserve_test_then_exit_confirms_draft(self):
    host = self.launch()
    self.connect()
    self.state("ready")
    self.assertIsNone(
      self.evaluate("window.__TAURI_INTERNALS__.invoke('get_tray_error')")
    )
    window = self.window(host)
    input_selector = self.start_draft_test()
    self.assert_minimize_preserves_test(window, input_selector)

    win32gui.PostMessage(window, win32con.WM_CLOSE, 0, 0)
    wait_until(lambda: not win32gui.IsWindowVisible(window))
    (self.root / "allow-test-approval").touch()
    self.tray_click(host, win32con.WM_LBUTTONUP)
    wait_until(lambda: win32gui.IsWindowVisible(window))
    wait_until(lambda: "测试等待审批" in self.body())
    self.assertEqual(
      self.evaluate(f"document.querySelector({json.dumps(input_selector)}).value"),
      "下次发送的草稿",
    )
    approved_target = self.root / "restored-approval-report.txt"
    self.assertFalse(approved_target.exists())

    win32gui.PostMessage(window, win32con.WM_CLOSE, 0, 0)
    wait_until(lambda: not win32gui.IsWindowVisible(window))
    self.tray_click(host, win32con.WM_LBUTTONUP)
    wait_until(lambda: win32gui.IsWindowVisible(window))
    self.assertIn("测试等待审批", self.body())
    self.assertIn("托盘退出验收草稿", self.body())
    self.capture("tray-restored-approval.png")

    approve_choice = json.dumps('[aria-label="工具审批"] input[value="approve"]')
    self.evaluate(f"document.querySelector({approve_choice}).click()")
    self.click("提交决策")
    wait_until(lambda: "恢复后的审批已执行" in self.body() and "已完成" in self.body())
    self.assertEqual(approved_target.read_text(encoding="utf-8"), "approved in WebView")
    self.click("发送")
    wait_until(lambda: "测试等待审批" in self.body())
    target = self.root / "draft-test-report.txt"
    self.assertFalse(target.exists())

    self.quit(host)
    wait_until(lambda: "保存并离开" in self.body())
    self.assertEqual(self.snapshot()["state"], "ready")
    self.capture("quit-confirmation.png")
    self.click("继续编辑")
    self.click_test_entry()
    self.assertIn("测试等待审批", self.body())
    self.quit(host)
    wait_until(lambda: "保存并离开" in self.body())
    self.click("保存并离开")
    self.assertEqual(host.wait(timeout=25), 0)
    self.assertFalse(target.exists())
    self.assertIn(
      "托盘退出验收草稿", (self.root / "config.json").read_text(encoding="utf-8")
    )
    self.record(
      minimize_retained=True,
      tray_retained=True,
      restored_approval_executed=True,
      saved_before_exit=True,
      unapproved_file_written=False,
    )

  def test_window_x_without_tray_uses_exit_guard(self):
    (self.root / "missing-tray-icon").touch()
    host = self.launch()
    self.connect()
    self.state("ready")
    window = self.window(host)
    self.assertIn(
      "缺少应用图标",
      self.evaluate("window.__TAURI_INTERNALS__.invoke('get_tray_error')"),
    )
    input_selector = self.start_draft_test()
    self.assert_minimize_preserves_test(window, input_selector)
    self.capture("minimize-restored-running.png")
    (self.root / "allow-test-approval").touch()
    wait_until(lambda: "测试等待审批" in self.body())
    win32gui.PostMessage(window, win32con.WM_CLOSE, 0, 0)
    wait_until(lambda: "保存并离开" in self.body())
    self.assertTrue(win32gui.IsWindowVisible(window))
    self.assertEqual(self.snapshot()["state"], "ready")
    self.click("继续编辑")
    self.assertIsNone(host.poll())
    self.click_test_entry()
    self.assertIn("测试等待审批", self.body())
    self.assertEqual(
      self.evaluate(f"document.querySelector({json.dumps(input_selector)}).value"),
      "下次发送的草稿",
    )
    win32gui.PostMessage(window, win32con.WM_CLOSE, 0, 0)
    wait_until(lambda: "保存并离开" in self.body())
    self.capture("close-without-tray-confirmation.png")
    self.click("放弃并离开")
    self.assertEqual(host.wait(timeout=25), 0)
    self.assertFalse((self.root / "restored-approval-report.txt").exists())
    self.assertNotIn(
      "托盘退出验收草稿", (self.root / "config.json").read_text(encoding="utf-8")
    )
    self.record(
      minimize_retained=True,
      close_without_tray_confirmed=True,
      pending_approval_retained_on_continue=True,
      unapproved_file_written=False,
      draft_saved=False,
    )


if __name__ == "__main__":
  suite = unittest.TestSuite(
    [
      AgentEditorExitAcceptance(
        "test_tray_and_minimize_preserve_test_then_exit_confirms_draft"
      ),
      AgentEditorExitAcceptance("test_window_x_without_tray_uses_exit_guard"),
    ]
  )
  result = unittest.TextTestRunner(verbosity=2).run(suite)
  raise SystemExit(0 if result.wasSuccessful() else 1)
