# 智能体管理验证与复现

本页汇总截至 `0626adc` 的实施证据。各票数字属于当时的源码和测试范围，存在重叠。整理文档时仅检查文档链接与状态。

## 按改动选验证入口

| 修改范围 | 先跑的验证 | 重点 |
| --- | --- | --- |
| 配置、会话绑定、工具目录 | [配置存储](../../../tests/test_agent_store.py) · [编辑 API](../../../tests/test_agent_editing_api.py) · [新建会话 API](../../../tests/test_agent_creation_api.py) · [工具选择 API](../../../tests/test_agent_tool_selection_api.py) · [新会话 DOM](../../../frontend/tests/new-conversation-dom.test.mjs) | 版本冲突、配置变更后的新 Run、工具改名及失效、会话归属 |
| 默认、启停、删除 | [默认与启停 API](../../../tests/test_agent_availability_api.py) · [删除 API](../../../tests/test_agent_deletion_api.py) · [管理页 DOM](../../../frontend/tests/agent-management-dom.test.mjs) | 默认保护、活动 Run 竞争、待审批失效、历史可读 |
| 正式审批和固定子任务 | [审批配置 API](../../../tests/test_agent_approval_configuration_api.py) · [固定子任务 API](../../../tests/test_fixed_subagents_api.py) · [聊天审批链路](../../../tests/test_frontend_approval_flow.py) | 最新配置、精确暂停位置、实际执行者、同 Run 恢复与收尾 |
| 草稿测试和退出 | [草稿测试 API](../../../tests/test_agent_tests_api.py) · [抽屉 DOM](../../../frontend/tests/agent-test-dom.test.mjs) · [编辑器退出原生用例](../../../frontend/src-tauri/tests/agent_editor_exit_acceptance.py) | 临时存储隔离、原轮审批、清空、重新进入和托盘恢复 |
| 页面尺寸与桌面请求 | [跨尺寸原生用例](../../../frontend/src-tauri/tests/agent_responsive_acceptance.py) · [管理页原生用例](../../../frontend/src-tauri/tests/agent_management_acceptance.py) · [桌面生命周期](../../../tests/test_desktop_lifecycle.py) | 真实 WebView 布局、弹层、HTTP 预检、键盘焦点与正式会话回归 |

## 最终桌面验收

第 12 票使用同一最终构建，分批取得 6 项 Windows WebView2 验收通过。窗口尺寸是实际视口的 CSS 像素。测试使用可控模型和独立文件目录，通过实际 `write_file` 核对提交审批前后的副作用。

| 尺寸 | 通过的主要操作 |
| --- | --- |
| 1280 × 800 | 新建、编辑、保存、从会话列表指定智能体并完成运行 |
| 1440 × 900 | 复制后保存和开聊，抽屉宽 560 px 且从应用栏下展开，左侧未被遮挡的编辑区可用 |
| 1280 × 600 | 表单可滚动，工具可选，保存、停止、审批和离开确认可操作 |
| 390 × 844 | 默认预览、返回搜索、编辑、保存及开聊；测试覆盖工作区全宽，可查看审批、工具详情并回到底部 |

其余用例覆盖旧会话保留、默认、启停、过滤、删除确认、保存明确失败和结果待核实。第 11 票在正常 Windows 桌面权限下完成真实托盘复验，覆盖最小化、隐藏、恢复审批、批准后写入及退出保存。无托盘时的退出确认也已验证。

最终阶段前端完整回归曾通过 497 项，随后的受影响 DOM 专项通过 138 项，图标调整后的管理与测试抽屉专项通过 39 项。草稿测试 API 通过 19 项、正式聊天审批链路通过 1 项，桌面 PATCH 预检复验通过。TypeScript、Vite 构建、原生验收宿主构建及改动范围的 Ruff、ty 检查通过。

## 已知限制

- 最后一票沿用后端专项。旧 `test_agent_management_api.py` 的 12 项仍在创建 `AppConfig` 时使用旧 `checkpointer` 字段，测试主体未执行。第 11 票完整回归在该问题处提前停止。[测试夹具](../../../tests/test_agent_management_api.py#L28)
- 第 06、07、08 票的部分全量运行未形成完整通过结果，第 09 票部分普通取消或审批测试有基线可复现的等待超时。第 10 票曾有 3 项前端全量失败，串行复验通过，后续第 12 票另有一轮完整前端通过。阶段原始报告保留首次失败与复验记录。
- 桌面验收使用受控模型和真实 Windows WebView。中文输入覆盖 WebView 的输入法合成事件，供应商服务、逐款实体输入法、安装包分发和其他操作系统未纳入这轮验收。

## 常用复现命令

在仓库根目录运行 API 与 DOM 专项。原生验收先构建前端和 Tauri 验收宿主，再使用可启动窗口和系统托盘的 Windows 桌面会话。

```powershell
.venv/Scripts/python.exe -X utf8 -u -m unittest discover -s tests -p test_agent_tests_api.py -v
pnpm --dir frontend exec node --import ./tests/helpers/register-stylex.mjs --import tsx --test tests/agent-test-dom.test.mjs
pnpm --dir frontend run build
cargo build --offline --manifest-path frontend/src-tauri/Cargo.toml --example backend_window
$env:PYTHONPATH="$PWD;$PWD/frontend/src-tauri/tests"
.venv/Scripts/python.exe -X utf8 -u -m unittest agent_responsive_acceptance.AgentResponsiveAcceptance agent_responsive_acceptance.AgentResponsiveDraftAcceptance.test_drawer_layout_and_real_approval_across_sizes agent_management_acceptance.AgentManagementAcceptance -v
.venv/Scripts/python.exe -X utf8 -u -m unittest agent_editor_exit_acceptance.AgentEditorExitAcceptance -v
```

## 本机原始证据

以下均为原开发工作区 `.scratch/agent-management/verification/` 下的相对路径。完整命令、实际模型、分批统计、审查记录及原始截图仍可由这些报告定位。

| 开发票 | 主要阶段证据 | 路径 |
| --- | --- | --- |
| 01 | 内置智能体、已有历史、管理页及初次原生验收 | `report.md`、`config-storage/report.md` |
| 02–05 | 按次装配、新建与复制、默认与启停、工具稳定引用 | `02-final/report.md` 至 `05-final/report.md` |
| 06–07 | 最新配置、兼容校验、固定子任务、执行者审批及重启恢复 | `06-final/report.md`、`07-final/report.md` |
| 08–10 | 删除接收竞争、草稿多轮及隔离、真实工具审批与清空 | `08-final/report.md`、`09-final/report.md`、`10-final/report.md` |
| 11 | 一次请求补清、无托盘退出、真实托盘隐藏与恢复 | `11-final/report.md`、`11-final/native-tray-desktop-rebuilt.log` |
| 12 | 四种尺寸截图、桌面 PATCH 预检及最终专项 | `12-final/report.md`、`12-final/native-delivery.log`、`12-final/native-management-delivery.log` |
