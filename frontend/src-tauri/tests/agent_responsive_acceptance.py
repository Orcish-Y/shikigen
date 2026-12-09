"""Ticket 12: operate the shipped agent workspace in a resized real WebView."""

import json

from agent_editor_exit_acceptance import DraftTestWindowAcceptance
from client_acceptance import ClientAcceptance
from responsive_navigation_acceptance import ResponsiveNavigationAcceptance
from tool_library_acceptance import ToolLibraryWindowAcceptance
from window_acceptance import REPO, wait_until


class ResponsiveAgentControls(ToolLibraryWindowAcceptance):
  artifact_root = REPO / ".scratch/agent-management/verification/12-final/native"
  resize_window = ResponsiveNavigationAcceptance.resize_window

  def measure_layout(self):
    return self.evaluate("""(() => {
      const measure = selector => {
        const element = document.querySelector(selector);
        if (!element?.getClientRects().length) return null;
        const {x,y,width,height} = element.getBoundingClientRect();
        return {x,y,width,height};
      };
      return {width:innerWidth,height:innerHeight,
        overflow:document.documentElement.scrollWidth>innerWidth,
        workspace:measure('.tools-workspace'),
        list:measure('[aria-label="智能体列表"]'),
        prompt:measure('textarea[aria-label="系统指令"]'),
        model:measure('[aria-label="编辑模型"]'),
        drawer:measure('[aria-label="智能体草稿测试"]')};
    })()""")

  def click_visible(self, selector, text=None):
    # Scroll as a user can, then require the actual pointer target to be unobstructed.
    def find_coordinates():
      return self.evaluate(f"""(() => {{
      const label = {json.dumps(text)};
      function matchesLabel(candidate) {{
        if (label === null || candidate.innerText.trim() === label) return true;
        const heading = candidate.querySelector('strong')?.cloneNode(true);
        heading?.querySelectorAll('[aria-hidden=true]').forEach(icon => icon.remove());
        return heading?.textContent.trim() === label;
      }}
      const element = [...document.querySelectorAll({json.dumps(selector)})]
        .find(candidate => !candidate.matches(':disabled')
          && !candidate.closest('[inert]')
          && candidate.getClientRects().length && matchesLabel(candidate));
      if (!element) return null;
      element.scrollIntoView({{block:'nearest',inline:'nearest'}});
      const rect = element.getBoundingClientRect();
      const x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
      return element.contains(document.elementFromPoint(x,y)) ? {{x,y}} : null;
    }})()""")

    try:
      coordinates = wait_until(find_coordinates)
    except AssertionError as error:
      raise AssertionError(
        f"No unobstructed control for {selector!r} {text!r}"
      ) from error
    self.call(
      "Input.dispatchMouseEvent",
      type="mousePressed",
      **coordinates,
      button="left",
      clickCount=1,
    )
    self.call(
      "Input.dispatchMouseEvent",
      type="mouseReleased",
      **coordinates,
      button="left",
      clickCount=1,
    )

  def fill_visible(self, selector, value):
    self.click_visible(selector)
    self.evaluate("document.activeElement.select()")
    self.call("Input.insertText", text=value)

  def open_preview(self, width, height):
    host = self.launch()
    self.connect()
    base = self.state("ready")["base_url"]
    wait_until(lambda: self.evaluate("Boolean(document.querySelector('.app'))"))
    self.resize_window(host, width, height)
    self.navigate_to_agents(is_mobile=width < 768)
    self.wait_for_preview("内置助手")
    return host, base

  def navigate_to_agents(self, is_mobile):
    if is_mobile:
      self.click_visible('.chat-toolbar [aria-label="打开菜单"]')
      self.click_visible("dialog[open] button", "主导航")
      self.click_visible("dialog[open] button", "智能体")
    else:
      self.click_visible('.workspace > .navigation [aria-label="智能体"]')

  def wait_for_preview(self, name):
    wait_until(
      lambda: self.evaluate(
        "document.querySelector('[aria-label=\"智能体预览\"] h1')?.innerText === "
        + json.dumps(name)
      )
    )


class AgentResponsiveAcceptance(ResponsiveAgentControls):
  set_draft = ClientAcceptance.set_draft

  def save_agent_and_run_conversation(self, width, height, should_copy=False):
    _, base = self.open_preview(width, height)
    is_mobile = width < 768
    if is_mobile:
      self.assertIsNone(self.measure_layout()["list"])
      self.click_visible('[aria-label="返回智能体列表"]')
      self.fill_visible('[aria-label="搜索智能体"]', "不存在的智能体")
      wait_until(lambda: "没有匹配的智能体" in self.body())
      self.fill_visible('[aria-label="搜索智能体"]', "内置")
      self.click_visible('[aria-label="已保存智能体"] button[aria-current]')
      self.assertIsNone(self.measure_layout()["list"])
    self.click_visible(
      "button",
      "复制智能体" if should_copy else "编辑智能体" if is_mobile else "新建智能体",
    )
    wait_until(lambda: self.measure_layout()["list"] is None)
    name = f"跨尺寸智能体 {width}"
    self.fill_visible('[aria-label="名称"]', name)
    self.fill_visible(
      'textarea[aria-label="系统指令"]', "# 独立系统指令\n\n" + "长指令\n" * 24
    )
    self.click_visible("button", "保存智能体")
    wait_until(
      lambda: "已保存智能体配置" in self.body() or "智能体已保存" in self.body()
    )
    self.click_visible("button", "返回预览")
    self.wait_for_preview(name)
    catalog = self.client.get(base + "/api/agents").json()
    agent = next(agent for agent in catalog["data"] if agent["name"] == name)
    self.assertEqual(catalog["default_agent_id"], "builtin-assistant")
    self.assertFalse(self.measure_layout()["overflow"])
    self.screenshot()
    if is_mobile:
      self.click_visible('[aria-label="智能体预览"] [aria-label="打开菜单"]')
      self.click_visible("dialog[open] button", "对话")
      self.click_visible('.chat-toolbar [aria-label="打开菜单"]')
    else:
      self.click_visible('.workspace > .navigation [aria-label="对话"]')
    self.click_visible('[aria-label="选择智能体开聊"]')
    self.click_visible('[role="menuitem"]', name)
    wait_until(
      lambda: self.evaluate(
        f"Boolean(document.querySelector({json.dumps(f'[aria-label="所属智能体：{name}"]')}))"
      )
    )
    self.set_draft("以所选智能体发送")
    self.click_visible(".chat-workspace button", "发送")

    def completed_conversation():
      threads = self.client.get(base + "/api/threads?limit=20").json()["data"]
      return next(
        (
          thread
          for thread in threads
          if thread["agent_id"] == agent["id"] and thread["run_status"] == "completed"
        ),
        None,
      )

    thread = wait_until(completed_conversation)
    self.record(
      agent_id=agent["id"], thread_id=thread["id"], layout=self.measure_layout()
    )

  def test_create_and_chat_at_1280_by_800(self):
    self.save_agent_and_run_conversation(1280, 800)

  def test_copy_and_chat_at_1440_by_900(self):
    self.save_agent_and_run_conversation(1440, 900, should_copy=True)

  def test_browse_edit_and_chat_at_390_by_844(self):
    self.save_agent_and_run_conversation(390, 844)

  def configure_save_response_failures(self):
    entry = self.root / "app/desktop.py"
    original_patch = 'with patch("shikigen.core.agent._create_lead_graph", new=agent):'
    source = entry.read_text(encoding="utf-8")
    self.assertIn(original_patch, source)
    entry.write_text(
      source.replace(
        original_patch,
        """
from app.server import create_app
from fastapi.responses import JSONResponse

def create_app_with_save_response_failures(*args, **kwargs):
    app = create_app(*args, **kwargs)
    save_attempt = 0

    @app.middleware("http")
    async def fail_selected_save_responses(request, call_next):
        nonlocal save_attempt
        marker = pathlib.Path("agent-save-failure-target")
        if request.method != "PUT" or not marker.exists():
            return await call_next(request)
        if request.url.path != marker.read_text(encoding="utf-8"):
            return await call_next(request)
        save_attempt += 1
        if save_attempt == 1:
            return JSONResponse({"detail": "fixture rejected save"}, status_code=409)
        saved = await call_next(request)
        if save_attempt == 2 and saved.status_code == 200:
            return JSONResponse({"detail": "save response unavailable"}, 503)
        return saved

    return app

with (
    patch("app.server.create_app", new=create_app_with_save_response_failures),
    patch("shikigen.core.agent._create_lead_graph", new=agent),
):""",
      ),
      encoding="utf-8",
    )

  def test_visibility_default_delete_and_save_feedback(self):
    self.configure_save_response_failures()
    host, base = self.open_preview(1280, 800)
    name = "管理流程验收"
    self.click_visible("button", "复制智能体")
    self.fill_visible('[aria-label="名称"]', name)
    self.click_visible("button", "保存智能体")
    wait_until(lambda: "智能体已保存。" in self.body())
    self.click_visible("button", "返回预览")
    self.wait_for_preview(name)
    catalog_url = base + "/api/agents"
    catalog = self.client.get(catalog_url).json()
    agent_id = next(agent["id"] for agent in catalog["data"] if agent["name"] == name)
    preview_buttons = '[aria-label="智能体预览"] button'
    agent_entries = '[aria-label="已保存智能体"] button'
    hide_disabled = '[aria-label="智能体列表"] [role="switch"]'
    self.click_visible(preview_buttons, "设为默认智能体")
    wait_until(
      lambda: self.client.get(catalog_url).json()["default_agent_id"] == agent_id
    )
    wait_until(lambda: "已设置默认智能体。" in self.body())
    self.click_visible(agent_entries, "内置助手")
    self.wait_for_preview("内置助手")
    self.click_visible(preview_buttons, "设为默认智能体")
    wait_until(
      lambda: (
        self.client.get(catalog_url).json()["default_agent_id"] == "builtin-assistant"
      )
    )
    wait_until(lambda: "已设置默认智能体。" in self.body())
    self.click_visible(agent_entries, name)
    self.wait_for_preview(name)
    self.click_visible(preview_buttons, "停用智能体")
    wait_until(lambda: "智能体已停用。" in self.body())
    self.click_visible(hide_disabled)
    self.wait_for_preview("内置助手")
    self.click_visible(hide_disabled)
    self.click_visible(agent_entries, name)
    self.click_visible(preview_buttons, "启用智能体")
    wait_until(lambda: "智能体已启用。" in self.body())

    (self.root / "agent-save-failure-target").write_text(
      "/api/agents/" + agent_id, encoding="utf-8"
    )
    self.resize_window(host, 390, 844)
    self.click_visible('[aria-label="返回智能体列表"]')
    self.click_visible(agent_entries, name)
    self.click_visible(preview_buttons, "编辑智能体")
    self.fill_visible('[aria-label="说明"]', "两种保存错误均保留此草稿")
    self.click_visible("button", "保存智能体")
    wait_until(lambda: "保存失败" in self.body())
    self.click_visible("button", "保存智能体")
    wait_until(lambda: "保存结果待核实" in self.body())
    self.screenshot()
    self.assertEqual(
      self.evaluate("document.querySelector('[aria-label=\"说明\"]').value"),
      "两种保存错误均保留此草稿",
    )
    self.click_visible("button", "核实保存结果")
    wait_until(lambda: "智能体已保存。" in self.body())
    self.click_visible("button", "返回预览")
    self.wait_for_preview(name)
    self.click_visible(preview_buttons, "删除智能体")
    self.click_visible("dialog[open] button", "取消")
    self.wait_for_preview(name)
    self.click_visible(preview_buttons, "删除智能体")
    self.click_visible("dialog[open] button", "确认删除")
    self.wait_for_preview("内置助手")
    self.assertEqual(self.client.get(catalog_url + "/" + agent_id).status_code, 404)
    self.record(agent_id=agent_id, is_deleted=True, layout=self.measure_layout())


class AgentResponsiveDraftAcceptance(
  ResponsiveAgentControls, DraftTestWindowAcceptance
):
  def test_drawer_layout_and_real_approval_across_sizes(self):
    host, _ = self.open_preview(1280, 600)
    self.click_visible("button", "新建智能体")
    self.fill_visible('textarea[aria-label="系统指令"]', "长系统指令\n" * 32)
    short = self.measure_layout()
    self.assertGreaterEqual(short["prompt"]["height"], 320)
    self.capture("1280x600-editor.png")
    self.click_visible("button", "选择工具")
    self.fill_visible('dialog[open] [aria-label="搜索工具"]', "write_file")
    self.click_visible('dialog[open] [aria-label="可选工具"] input')
    self.click_visible("dialog[open] button", "完成选择")
    self.click_visible("button", "取消新建")
    self.click_visible("dialog[open] button", "继续编辑")
    self.click_visible("button", "保存智能体")
    wait_until(lambda: "智能体已保存" in self.body())
    input_selector = '[aria-label="智能体草稿测试"] textarea[aria-label="消息草稿"]'
    self.click_visible('[aria-label="打开智能体测试"]')
    self.click_visible(input_selector)
    self.call("Input.imeSetComposition", text="ting", selectionStart=4, selectionEnd=4)
    self.press_key("Enter", "Enter", 229)
    self.call("Input.insertText", text="先停止这次运行")
    self.assertFalse((self.root / "test-model-started").exists())
    self.click_visible('[aria-label="智能体草稿测试"] button', "发送")
    wait_until(lambda: (self.root / "test-model-started").exists())
    self.click_visible('[aria-label="智能体草稿测试"] button', "取消运行")
    wait_until(lambda: "已取消" in self.body())
    self.click_visible("button", "收起测试")
    desktop = self.resize_window(host, 1440, 900)
    self.click_visible('[aria-label="打开智能体测试"]')
    drawer_layout = self.measure_layout()
    self.assertEqual(drawer_layout["drawer"]["width"], 560)
    self.assertEqual(drawer_layout["drawer"]["y"], desktop["workspace"]["y"])
    self.assertEqual(drawer_layout["prompt"], desktop["prompt"])
    self.assertEqual(drawer_layout["model"], desktop["model"])
    self.capture("1440x900-drawer.png")
    self.press_key("Tab", "Tab", 9)
    self.assertTrue(
      self.evaluate(
        "Boolean(document.activeElement.closest('[aria-label=\"智能体草稿测试\"]'))"
      )
    )
    self.fill_visible('textarea[aria-label="系统指令"]', "桌面左侧仍可编辑")
    self.click_visible('[aria-label="选择智能体图标"]')
    wait_until(lambda: self.measure_layout()["drawer"] is None)
    self.capture("1440x900-icon-picker.png")
    self.click_visible('dialog[open] [aria-label="罗盘"]')
    self.click_visible("dialog[open] button", "完成选择")
    self.click_visible('[aria-label="打开智能体测试"]')
    self.assertTrue(
      self.evaluate(
        "document.querySelector('[aria-label=\"智能体草稿测试\"] h2')"
        '.innerText.includes("🧭")'
      )
    )
    self.fill_visible(input_selector, "请写入草稿测试报告")
    self.click_visible("button", "扩展测试")
    self.assertEqual(
      self.measure_layout()["drawer"]["width"], desktop["workspace"]["width"]
    )
    self.click_visible("button", "恢复抽屉")
    self.click_visible("button", "收起测试")
    self.assertEqual(
      self.evaluate('document.activeElement.getAttribute("aria-label")'),
      "打开智能体测试",
    )
    self.click_visible('[aria-label="打开智能体测试"]')
    self.assertEqual(
      self.evaluate(f"document.querySelector({json.dumps(input_selector)}).value"),
      "请写入草稿测试报告",
    )
    self.click_visible('[aria-label="智能体草稿测试"] button', "发送")
    (self.root / "allow-test-approval").touch()
    wait_until(lambda: "测试等待审批" in self.body())
    target = self.root / "restored-approval-report.txt"
    self.assertFalse(target.exists())
    self.resize_window(host, 1280, 600)
    self.click_visible('.approval-options input[value="approve"]')
    self.click_visible("button", "提交决策")
    wait_until(lambda: "恢复后的审批已执行" in self.body())
    self.assertEqual(target.read_text(encoding="utf-8"), "approved in WebView")
    self.capture("1280x600-approved.png")
    self.fill_visible(input_selector, "手机布局报告")
    self.click_visible('[aria-label="智能体草稿测试"] button', "发送")
    wait_until(lambda: "测试等待审批" in self.body())
    target = self.root / "draft-test-report.txt"
    self.assertFalse(target.exists())
    phone = self.resize_window(host, 390, 844)
    self.assertFalse(phone["overflow"])
    self.assertEqual(phone["drawer"]["width"], phone["workspace"]["width"])
    self.assertGreater(phone["model"]["y"], phone["prompt"]["y"])
    approval_parameters = ".approval-action:has(.approval-options) .approval-parameters"
    self.click_visible(f"{approval_parameters} summary")
    self.assertIn(
      target.name,
      self.evaluate(
        f"document.querySelector({json.dumps(approval_parameters)}).innerText"
      ),
    )
    self.click_visible(f"{approval_parameters} button", "查看完整内容")
    self.assertIn(
      target.name,
      self.evaluate('document.querySelector(".content-viewer").innerText'),
    )
    self.press_key("Escape", "Escape", 27)
    self.assertIn("测试等待审批", self.body())
    self.screenshot()
    self.click_visible('.approval-options input[value="approve"]')
    self.click_visible("button", "提交决策")
    wait_until(lambda: target.exists() and "恢复后的审批已执行" in self.body())
    self.assertEqual(target.read_text(encoding="utf-8"), "approved in WebView")
    tool_selector = '.tool-block[data-tool-id="draft-test-report"]'
    self.click_visible(f"{tool_selector} .tool-summary")
    self.click_visible(f'{tool_selector} .tool-section-heading[aria-controls$="-raw"]')
    self.click_visible(
      f'{tool_selector} .tool-section:has(pre[aria-label="结果记录 JSON"]) '
      '.content-block:has(pre[aria-label="结果记录 JSON"]) button',
      "查看完整内容",
    )
    self.assertIn(
      "draft-test-report",
      self.evaluate('document.querySelector(".content-viewer").innerText'),
    )
    self.click_visible("button", "返回测试对话")
    self.assertIn("恢复后的审批已执行", self.body())
    timeline = '[aria-label="智能体草稿测试"] .timeline'
    coordinates = self.evaluate(f"""(() => {{
      const element = document.querySelector({json.dumps(timeline)});
      const rect = element.getBoundingClientRect();
      return {{x:rect.x + 20, y:rect.y + 20}};
    }})()""")
    self.call(
      "Input.dispatchMouseEvent",
      type="mouseWheel",
      **coordinates,
      deltaX=0,
      deltaY=-1600,
    )
    self.click_visible("button", "回到底部")
    wait_until(
      lambda: self.evaluate(f"""(() => {{
      const timeline = document.querySelector({json.dumps(timeline)});
      return timeline.scrollHeight - timeline.clientHeight - timeline.scrollTop < 4;
    }})()""")
    )
    self.record(short=short, desktop=drawer_layout, phone=phone)
