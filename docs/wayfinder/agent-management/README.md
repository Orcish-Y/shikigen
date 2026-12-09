# 智能体管理开发指南

整理于 2026-12-09，代码基线为 `0626adc`。首版已完成 12 张开发票，覆盖智能体配置、正式会话、固定子任务、草稿测试和桌面操作。第一次接手先读本页，再按要改的功能查实现；原票和验收项见[实施索引](implementation/index.md)，测试结果见[验证与复现](validation.md)。

## 从哪里开始读

| 想了解的内容 | 建议阅读顺序 |
| --- | --- |
| 智能体怎样保存、怎样绑定到会话 | 先读下方的「配置与正式会话」，再看配置读写、会话创建和运行接收。[配置服务](../../../packages/harness/shikigen/runtime/agents.py) · [配置存储](../../../packages/harness/shikigen/persistence/agent_store.py) · [会话服务](../../../packages/harness/shikigen/runtime/threads.py) · [RunService](../../../packages/harness/shikigen/runtime/runs.py) |
| 工具、子任务和审批怎样装配 | 先看 `RunAgentAssembly` 怎样组合主图和工具绑定，再看固定子任务与同 Run 恢复。[工具装配](../../../packages/harness/shikigen/core/agent_assembly.py) · [Agent 工厂](../../../packages/harness/shikigen/core/agent.py) · [固定子智能体实现](fixed-subagent-implementation.md) |
| 测试为何能复用聊天，又有独立历史 | 先看测试会话的存储和运行所有权，再看审批恢复、停止、关闭和重新进入。[多轮测试实现](draft-test-implementation.md) · [工具与审批](draft-test-tools-development.md) · [离开与清理](editor-exit-development.md) |
| 管理、编辑和测试页面怎样配合 | 先看实际交互和尺寸验收，再对照设计稿与组件。[跨尺寸实现](responsive-workflow-development.md) · [界面设计](../../../frontend/design.md#智能体页面原型) · [列表与预览](../../../frontend/src/components/agents/AgentsWorkspace.tsx) · [编辑器](../../../frontend/src/components/agents/AgentEditor.tsx) · [测试抽屉](../../../frontend/src/components/agents/AgentTestDrawer.tsx) |
| 下一轮怎样委派给其他智能体 | 从现有执行者身份、工具绑定、审批位置和资源所有权往下读。[委派扩展指南](delegation-extension-guide.md) |

## 配置与正式会话

- `config.json.agent_library` 保存智能体配置和默认指定。智能体管理与运行依赖预先提供的内置配置，加载和查询不会自动补写配置。会话在 SQLite 中保存稳定的 `agent_id`，预备好内置配置后，启动时为已有会话补齐归属。应用级模型供应商和工作目录仍在全局配置中。显式清空主系统指令后，工厂不补系统消息。[配置契约](../../../packages/harness/shikigen/contracts/agents.py) · [内置智能体接入](implementation/01-builtin-agent-history.md) · [配置编辑](implementation/02-edit-agent-configuration.md)
- 新会话按钮使用默认智能体，右侧下拉可选择其他已启用的智能体。创建接口返回 `thread_id`，列表和详情分别读取，共用 `ThreadDetail`。改默认只影响随后创建的会话。设默认和启停成功返回 204，页面重读列表取得结果。当前默认须先换掉才能停用或删除，内置智能体受删除保护。[会话路由](../../../app/routes/thread.py) · [智能体路由](../../../app/routes/agents.py)
- 正式会话开始新一轮或审批继续时按 `agent_id` 重新读已保存配置并装配，复用现有 `RunService`。审批沿用原 `run_id` 与精确 checkpoint，按原执行者核对工具身份、参数和暂停位置。确认不兼容时终结原审批，临时读取故障时保留审批供重试。保存配置不会替换正在执行的图。[审批恢复](implementation/06-resume-with-latest-configuration.md) · [固定子智能体实现](fixed-subagent-implementation.md)
- 停用阻止新会话、发送和审批继续，既有历史仍可读，已经执行中的任务按原流程收尾。软删除会保留 ID 和配置供历史显示。删除前由 `RunService` 查已提交的运行状态，有运行中任务就阻止删除，只有待审批任务时先取消并收尾，再提交删除。[删除设计与竞态](agent-deletion-development.md)

## 工具与固定委派

工具按稳定引用从内置目录或工具库装配，改名不改变工具的引用身份。普通工具和固定委派有各自的选择入口。打开固定委派后，主智能体可以通过 `task` 调用单层的 `general` 或 `bash`。子类型有显式模型时优先使用，否则继承主运行实际采用的模型；显式工具列表独立装配，可以包含主智能体未选的工具，未配置时继承，空列表表示无工具。工具资格、执行权限和审批规则仍生效。[工具引用](implementation/05-tool-selection-and-stable-references.md) · [固定子智能体实现](fixed-subagent-implementation.md)

## 草稿测试与窗口

- 测试从首次发送时创建，有独立 Thread、私有内存 SQLite 和内存 checkpoint。它复用正式聊天的运行服务、审批和消息组件，从自己的内存存储读取历史。每轮新消息使用发送时的草稿；本轮审批继续使用该轮发送时的草稿，工具定义仍按共享工具库规则读取。发送与审批都从原 POST 响应收 SSE。断流导致结果未知时，抽屉保留已收到的内容，可以用已知的运行 ID 停止，或清空测试。[草稿测试路由](../../../app/routes/agent_tests.py) · [测试会话管理](../../../packages/harness/shikigen/runtime/agent_tests.py) · [测试审批](draft-test-tools-development.md)
- 保存后留在编辑器、收起抽屉、最小化和隐藏到系统托盘都会保留当前测试。停止保留测试对话；清空、确认离开编辑器或退出应用时，先等未结束的运行收尾，再释放存储。重新进入智能体页面时用一次 `DELETE /api/agent-tests` 补清，后端清理完成后才返回。已经发生的工具副作用随真实环境保留。[离开与清理](editor-exit-development.md)
- 浏览时左侧为列表、右侧为预览，默认项置顶且首次进入选中；窄屏先显示预览，可返回列表。编辑时隐藏列表，宽屏编辑区左为系统指令，右为运行配置，窄屏纵向排列。贴边测试按钮从右侧展开抽屉，手机宽度下覆盖工作区。[布局与尺寸](responsive-workflow-development.md) · [原生验收](validation.md#最终桌面验收)

## 后续范围与历史资料

已保存智能体之间的委派和有界多层委派属于下一轮，目标许可、深度、预算和上下文交接继续在扩展设计中确认。测试抽屉的断流重连与工具失效的专门表单定位也保留为后续工作。[委派交接](delegation-extension-guide.md#5-下一轮开始前需要确认的产品规则) · [测试后续](draft-test-tools-development.md#连接中断时怎么处理)

[决策地图](map.md)和 `tickets/001–006` 记录开发前的功能、设计和调查决议；[历史规格与发布记录](../../archive/2026-12-09/agent-management/README.md)保留当时的需求和演变。查最终操作或代码时，从本页与各主题实现记录进入。
