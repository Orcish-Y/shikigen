# 草稿临时多轮测试实现记录

更新日期：2026-12-08。对应[第 09 票](../../../.scratch/agent-management/issues/09-draft-multiturn-test.md)，设计背景见[系统分析与开发设计](draft-test-development.md)。本文记录第 09 票的无工具草稿测试，工具和审批的接入见[第 10 票实现说明](draft-test-tools-development.md)，宿主窗口和失联回收由第 11 票接续。

## 当前行为

编辑器右侧入口展开覆盖测试抽屉，可收起、按 Esc 收起或扩展。未保存草稿和停用智能体均可显式测试；每次发送复制当时的草稿，同一次测试保留前文。后续编辑不热替换当前运行，下一轮采用新草稿并提示变化。

2026-12-08 用户确认：新建保存成功后保持当前编辑页面，保留测试对话和输入，不跳转只读预览。前端取得后端生成的 ID 后独立读取详情、更新保存基线；详情读取失败只核实原 ID，不再次创建。保存后的默认指定等操作使用取得的正式 ID。

清空等待原测试执行退出和读写收尾，保留配置草稿，随后从新测试开始。正常确定离开编辑器时同样等待测试结束；选择继续编辑或保存结果尚不明确时不提前销毁测试。

## 运行装配与隔离

[AgentTestService 与 AgentTestSession](../../../packages/harness/shikigen/runtime/agent_tests.py)分别管理测试注册表和单次测试的资源。每次测试拥有：

- 通过 `ChatStore.open_private_memory()` 打开的精确 `:memory:` 私有连接，不进行路径拼接、文件锁或共享缓存装配。
- 独立 `InMemorySaver`、执行注册表、运行协调器及生命周期实例。
- 私有 Thread 和提交关联；Thread 不借用正式 `agent_id`，未保存草稿无需先创建智能体。

[RunService.start_run](../../../packages/harness/shikigen/runtime/runs.py)接收可选的 `run_configuration`。草稿测试在测试会话内提取本次发送的 `AgentRunConfiguration`。正式入口在接收运行时读取会话所属智能体的已保存配置，再提取同一种运行配置。两条路径都通过 [AgentService.create_run_agent](../../../packages/harness/shikigen/runtime/agents.py)装配执行图。

模型、消息接入、流式预览、结算、用量和取消使用原有运行模块。测试不替换应用 Runtime 的 store 或 checkpointer，也不重新启动应用级 Runtime。借用的 ToolLibrary 由应用拥有，单次测试结束不关闭它；应用整体关闭时先回收测试，再释放共享工具基础设施。

`Runtime` 新增 `agent_tests` 依赖字段。仓库中的产品 Runtime 仅由 `assemble_runtime` 构造，标准 `assemble_runtime`／`open_runtime` 入口已同步；外部若直接调用 Runtime 数据类构造函数，需要补充这一依赖。正式 HTTP 路径和磁盘存储格式保持原契约。

## 公开接口与资源结束

[测试路由](../../../app/routes/agent_tests.py)提供四个入口。创建 `POST /api/agent-tests` 返回 `test_session_id` 和 `thread_id`。发送 `POST /api/agent-tests/{test_session_id}/stream` 通过 SSE 交付本轮的消息、事件和用量。主动取消 `POST /api/agent-tests/{test_session_id}/runs/{run_id}/cancel` 停止本轮并保留对话。关闭 `DELETE /api/agent-tests/{test_session_id}` 释放整个测试会话。

创建使用后端生成的新身份。发送只携带消息和草稿，通过 `RunService.start_run()` 创建本轮执行，直接订阅执行流。已有活动 Run 时再次发送返回 409。关闭中的测试在取锁前及取锁后都拒绝新操作，避免新请求等待被清理的连接。

关闭顺序为停止接收、请求取消、等待执行和读写退出、关闭连接、删除所属 checkpoint、移除活动测试。调用方断开后，已接收的操作或关闭任务仍会完成。重复关闭返回成功，已结束测试的发送返回 410。应用退出时回收遗留的测试，编辑器失联回收由第 11 票接续。

缓存策略使用仅包装测试响应发送的纯 ASGI 模块。正式 HTTP 请求及其他 ASGI scope 原样转发，不增加 `BaseHTTPMiddleware` 任务层。测试业务错误、校验响应和 SSE 使用 `no-store`。

## 前端状态与共用聊天

[AgentTestController](../../../frontend/src/agent-test-state.ts)归属当前编辑器，只在内存中保存输入、测试身份和运行投影。它不进入正式 ConversationStore 的会话列表，不访问 localStorage 或 sessionStorage。消息、预览和运行事实复用 `RunProjection`。

控制器按当前测试、发送流和 Run 核对异步结果。创建期间清空会等待原请求返回并关闭对应测试。测试和正式聊天共用 `RunStream` 合并消息并核对终态，测试用 SSE 生命周期事件展示失败原因。主动取消后等发送流交付中止正文并结束，再允许下一次发送。测试范围限于同一次编辑期间的连续对话，连接中止时显示发送错误。

[测试抽屉](../../../frontend/src/components/agents/AgentTestDrawer.tsx)复用 Conversation、Composer、ContentViewer、RunFailure 和 RunUsage。共用 Conversation 支持不含正式 ID 的草稿名称／图标展示；Composer 支持实例独立输入 ID、临时保留提示和当前智能体占位文案。正式聊天默认输入 ID 保持兼容。抽屉新增样式使用 StyleX，阴影由共享主题变量维护。

抽屉覆盖编辑工具栏下方的配置区域，保存和返回保持可达，底层双栏按原宽度布局。打开后将焦点移入抽屉，按 Esc 或点击收起后将焦点还给右侧入口。输入法组合和模态弹层优先处理 Esc。收起时保留测试、输入和阅读位置，清空后重新开始跟随新内容。内容详情可在抽屉内部打开并返回。配置弹层打开前收起测试。运行期间仍可编辑输入，下一轮需要在终态后手动发送。

## 验证入口与审查记录

- [公开 HTTP 与 SSE 专项](../../../tests/test_agent_tests_api.py)覆盖草稿装配、多轮配置变化、隔离、重新发送相同消息时创建新 Run、关闭等待、取消后通过同一发送流收到中止正文、正式聊天并行、模型装配失败和磁盘标记检查。
- [测试抽屉 DOM 专项](../../../frontend/tests/agent-test-dom.test.mjs)覆盖共用输入、收起与 Esc、清空等待、SSE 失败原因和用量、迟到的取消响应，以及保存后保留测试和使用正式 ID 设默认。
- [智能体管理 DOM 回归](../../../frontend/tests/agent-management-dom.test.mjs)：更新新建成功后的留页行为，保留创建一次、独立详情读取、迟到响应、保存与离开保护等检查。
- [真实组件布局入口](../../../frontend/tests/fixtures/agent-test-acceptance.html)：通过前端开发服务器访问 `/tests/fixtures/agent-test-acceptance.html`。该页面装配真实编辑器和抽屉，确定性配置传输只用于布局，不作为真实模型或 HTTP 集成证据。

完整命令、实际模型、计数、首次失败、日志和覆盖限制见[第 09 票最终验证](../../../.scratch/agent-management/verification/09-final/report.md)。测试子 agent 使用 `gpt-6-luna`、`max`。审查沿 Standards 与 Spec 两轴进行，原始发现和修复后的复验分别保留于[规范审查](../../../.scratch/agent-management/verification/09-final/standards-review.md)和[规格审查](../../../.scratch/agent-management/verification/09-final/spec-review.md)。

桌面验收通过项目的 Tauri 验收入口启动实际 WebView、当前前端构建及 Python 后端，使用临时数据目录与确定性模型。实机尺寸、操作结果和截图见最终验证报告。窗口 X、托盘、刷新失联与复杂子执行清理由后续票据接续。

## 第 10 和第 11 票的扩展位置

第 09 票显式传递草稿、私有存储、checkpoint 和测试所有者，落实[委派扩展指南](delegation-extension-guide.md)第 3.5、4 节的本票要求。

第 10 票需要在这一所有权内接通工具、固定子类型、审批及本 Run 草稿的恢复来源。当前测试不提供审批恢复入口；不能直接调用日常恢复流程，回到已保存主配置。子执行仍应使用本测试的存储、取消和 callbacks，不能因读取全局子类型配置而切回正式环境。

第 11 票复用可等待的结束入口，补充编辑器失效、窗口隐藏和失联回收。已保存目标委派、多层调度和测试历史持久化属于各自后续议题。
