# 智能体管理：现有能力基线

> 本文保留开发前的能力调查。首版交付后的行为与代码入口见[开发指南](README.md)。

> 调查日期：2026-10-31。用途：功能确认的事实依据，不是已批准的功能范围。仅静态阅读产品代码与既有文档；未运行应用或测试，未读取真实配置、环境变量或凭据。行号对应调查时工作区。

## 最重要的现状

当前聊天使用**应用启动时创建的一个主 Agent Graph**，所有会话共用它；会话历史和 checkpoint 按 `thread_id` 区分。现在没有可保存、列举、启停、设默认或分配给会话的“智能体档案”。因此，“把当前对话中的 Agent 添加到智能体页面”需要先定义并保存当前配置形成的档案，再补会话绑定与运行选择；不能视为把已有智能体列表换个页面显示。

证据链：

- `app/server.py:20`：应用 lifespan 调用 `open_runtime()`；`app/server.py:48` 只注册会话、运行、工作目录、工具路由。
- `packages/harness/shikigen/runtime/composition.py:87`：启动时加载应用配置、工作目录、存储、checkpoint、工具集合；`:103` 创建一次 `create_lead_agent()`；`:75` 把同一个 `agent` 注入 `RunService`。
- `packages/harness/shikigen/runtime/runs.py:456` 保存 `self.agent`；`:491` 启动新运行与 `:536` 审批恢复都传入它，不按会话查询智能体。
- `packages/harness/shikigen/core/loop.py:100` 用 `thread_id` 选择 Graph 上下文；`:116` 的 `AgentRunContext` 只有会话、运行身份。

## 能力与可见性

| 领域 | 已实现的事实 | 当前用户界面 | 对功能确认的含义 |
| --- | --- | --- | --- |
| 模型 | 应用级 `ModelConfig` 有 `default`（模型名）、`provider`、可选 `base_url`；通过 `init_chat_model` 构建。工厂可以由调用者覆盖 `model`。 | 聊天不提供模型配置；运行详情可看真实模型用量分项。 | 多个智能体分别选择模型、模型供应商目录、凭据配置与模型参数均无现成管理契约。 |
| 系统提示词 | 工厂接受 `system_prompt`；未传或空字符串时使用 `You are a helpful assistant.`。默认 HTTP Runtime 没有传入提示词。 | 无提示词编辑入口。聊天显示固定角色名 `shikigen Agent`。 | 后端工厂已有注入点；持久档案、提示词编辑与身份展示待建设。 |
| 主 Agent 工具 | 启动时装配内置时间、加法、文件、命令、搜索、网页抓取工具，以及旧 `mcp.servers` 发现的工具；再强制加入 `task`。 | 扩展页管理工具库，但没有为当前聊天选择工具的入口。 | 工具库管理与当前聊天工具集合并未接通。不能承诺当前已保存工具会自动出现在聊天 Agent 中。 |
| 工作目录 | 应用级 `workspace_root`；文件工具创建时绑定此根目录；只读资源服务也绑定同一个根目录。目录必须已存在。 | 会话中的本地资源按当前应用工作目录解析；无每个智能体选目录的表单。 | 每个智能体不同目录会涉及工具装配、图片／文件读取、宿主打开确认的范围，超过新增一个字段。 |
| 工具审批 | 顶层主 Agent 对 `write_file`、`bash` 固定要求批准／拒绝；审批暂停、恢复、取消已有运行服务。 | 聊天有审批卡片与取消操作。 | 审批基础设施可复用；每个智能体设置执行模式、逐工具审批、预算等尚无配置模型。 |
| 执行策略 | 内置 Goal middleware：输入以 `/goal ` 开头时由模型检查目标，最多自动续跑 5 次。错误处理与日志 middleware 固定组装。 | 无 Goal 配置或策略编辑页；可通过消息文本触发。 | 功能确实时应区分“当前可用命令”与“可配置智能体策略”。 |
| 子 Agent | `task(description, agent_type)` 支持固定的 `general`／`bash` 两种；同一个主模型、固定中文提示词、配置中的工具允许／禁止列表。子 Agent 不暴露 `task`。 | 无子 Agent 管理或选择页。 | 当前是固定委派机制，不是用户创建的智能体之间可配置的委派关系。 |
| 短期记忆／恢复 | 默认主 Agent Graph 使用 checkpoint 保存同一 `thread_id` 的上下文；支持 SQLite 或内存，默认 SQLite。会话与运行消息、事件、用量另有应用持久存储。 | 能读取会话历史、观察运行、审批恢复、取消。 | 有可运行的会话上下文延续能力；没有逐智能体“记忆开关／策略”的管理功能，也不是跨会话长期记忆。 |
| 长期记忆／知识／技能 | 本次检索未发现长期记忆、历史压缩、知识库检索或技能加载的产品实现。 | 扩展页 `Skill` 明确为“技能管理暂未开放”；知识库导航为待开放。 | 这些能力需要另行确认是否在本期范围；既有研究文档中的功能条目不代表已实现。 |
| 智能体生命周期 | 当前模型、提示词、工具与目录来自启动装配，没有智能体档案模型或 API。 | 主导航没有智能体入口；只有“对话／扩展”是可用页面。 | CRUD、复制、启停、默认、可用性检查、历史引用策略均待设计。 |

精确依据：

- 模型与应用配置：`packages/harness/shikigen/app_config.py:19`、`:65`、`:76`、`:114`；模型创建：`packages/harness/shikigen/core/model.py:6`。
- 提示词、工具和 middleware：`packages/harness/shikigen/core/agent.py:25`、`:57`、`:63`、`:74`；默认 Runtime 组装：`packages/harness/shikigen/runtime/composition.py:102`。
- 内置／旧 MCP 工具：`packages/harness/shikigen/core/tool_assembly.py:17`、`:30`。
- 工作目录：`packages/harness/shikigen/tools/builtin/filesystem.py:9`；工作区资源当前位于 [workspace.py](../../../packages/harness/shikigen/workspace.py)，全局资源接口见 [workspace 路由](../../../app/routes/workspace.py)。
- 审批：`packages/harness/shikigen/core/approval.py:16`、`:22`；Goal：`packages/harness/shikigen/middleware/goal_middleware.py:72`、`:84`、`:175`。
- 子 Agent 工具筛选、创建、调用：`packages/harness/shikigen/core/subagents.py:15`、`:68`、`:77`、`:89`。
- checkpoint：`packages/harness/shikigen/checkpoint/provider.py:13`；产品表：`packages/harness/shikigen/persistence/schema.py:5`。
- 导航与 Skill 占位：`frontend/src/components/Sidebar.tsx:59`、`:78`；`frontend/src/components/tools/ExtensionsWorkspace.tsx:100`。
- 固定聊天身份：`frontend/src/components/Conversation.tsx:121`；模型用量：`frontend/src/components/RunDetails.tsx:51`。

## 会话绑定与新建入口

**已实现：**

- `POST /api/threads` 无请求体，服务端只调用 `runtime.threads.create_thread()` 并返回 `thread_id`（`app/routes/thread.py:42`）。
- `ThreadService.create_thread()` 只有可选 `user_id`、`title`；`threads` 表只有 ID、用户、标题、时间；列表 `ThreadSummary` 也无智能体引用（`packages/harness/shikigen/runtime/threads.py:17`；`packages/harness/shikigen/persistence/schema.py:6`；`packages/harness/shikigen/contracts/threads.py:12`）。
- 发送消息请求只有 `message` 与兼容用可选 `thread_id`，实际会话来自路径；无模型、智能体、工具覆盖参数（`app/routes/run.py:94`、`:118`；`frontend/src/backend-client.ts:396`）。
- 会话栏右上角“新建”按钮只有 `onCreate: () => void`，没有下拉选择（`frontend/src/components/Sidebar.tsx:161`、`:228`）。前端 `createThread()` 是无请求体的 POST（`frontend/src/backend-client.ts:320`）。
- 聊天工具栏的滑杆按钮是“查看当前会话标题与时间”以及“运行详情”，不是 Agent 设置；运行详情展示身份、状态、时间、用量、事件和观察连接（`frontend/src/App.tsx:310`、`:328`；`frontend/src/components/RunDetails.tsx:84`）。

**待建设：**新建时明确选择智能体、默认智能体解析、会话持久绑定、历史会话显示身份、智能体修改／停用／删除后的已有会话与运行行为。当前没有“默认聊天智能体”字段，因此也不存在可直接迁移的默认选择记录。

## 工具库可以复用什么

已存在 `runtime.tools: ToolLibrary`（`packages/harness/shikigen/runtime/composition.py:41`、`:61`）。HTTP／Python／MCP 已保存工具有稳定 `id`、展示名 `display_name`、调用名 `name`、说明、输入／可选输出 schema、`enabled` 和超时；MCP 以 `connection_id`、`remote_name` 定位来源（`packages/harness/shikigen/contracts/tool_definitions.py:27`、`:115`、`:128`）。

| 接口 | 已有契约 |
| --- | --- |
| `get_tool(tool_id)` | 读取最新已保存定义和版本；缺失／配置错误明确报错。 |
| `build_tools(tool_ids)` | 按稳定 ID 有序去重并返回 `list[BaseTool]`；检查整组选项存在、启用、适配器、源码／连接；失败整组拒绝。构建不执行业务。 |
| `get_executable_tool_definitions(tool_ids)` | 按 ID 读取、核实存在／启用／适配器，可用于消费者装配前校验。 |
| `execute_tool(tool_id, inputs)` | 最新保存内容上的真实执行；统一输入校验、预算、结果与凭据遮盖。 |

代码：`packages/harness/shikigen/tools/tool_library.py:396`、`:450`、`:480`、`:520`、`:644`；工具实例：`packages/harness/shikigen/tools/tool_instance.py:15`；普通调用禁止执行已禁用工具：`packages/harness/shikigen/tools/executor.py:74`。

既定消费者契约还规定：已装配工具的名称／描述／schema 是装配时的信息；每次调用按 ID 读取最新定义；一次调用取得的定义、连接与源码形成该次调用内容，之后修改／禁用／删除影响下一次调用。相关决定在 [稳定 ID 与消费者复用](../tools-workflow/stable-id-consumer-reuse.md) 与 [保存结果、外部修改与调用生效规则](../tools-workflow/config-conflicts-call-snapshot.md)。这会直接影响智能体“保存后何时生效”的产品承诺。

## 影响功能确认的边界与命名

1. **智能体档案、运行中的 Graph、子 Agent 是三种不同对象。** 现有 `Runtime.agent` 指编译后的可执行 Graph；`SubagentsConfig` 指固定子任务工具配置。后续页面管理什么实体、运行记录引用什么身份，需要明确，不能把当前 Graph 对象直接当持久档案。
2. **`model.default` 是模型名，不是默认智能体。** 新增全局默认选择时应使用智能体领域的身份，避免把模型默认值当聊天入口默认值。
3. **两套 MCP 配置目前并存。** 主 Agent 读取旧 `mcp.servers`；扩展页工具库使用 `tool_library.mcp_connections` 与入库的 MCP 工具。新模块需决定如何接管旧入口，避免同一远端工具重复进入主 Agent。
4. **工具档案用稳定 ID，子 Agent 筛选目前用调用名。** `SubagentConfig.tools/disallowed_tools` 按 registry 名称匹配；工具库改名不改 ID。若把用户创建的智能体用于委派，需要统一引用语义；不能照搬当前按名配置。
5. **顶层审批不会自动成为子 Agent 审批。** 子 Agent 创建处只传 `model/tools/system_prompt`，未传顶层 approval middleware 或 checkpointer（`core/subagents.py:86`）。这是静态事实，未实机验证其完整运行传播；产品设计不能据此宣称子 Agent 已有同等审批／恢复能力。
6. **`task` 当前总被加入主 Agent。** 显式空 `task_tool_registry` 只会让子 Agent 无工具，不会移除委派入口（`core/agent.py:41`、`:57`）。“关闭子 Agent”不是现成布尔配置。
7. **目录范围不等于命令沙箱。** 文件路径函数约束根目录；`bash` 只是 `shell=True, cwd=root`，注释明确不提供 sandbox（`tools/builtin/filesystem.py:9`、`:58`）。每个智能体“权限”表单必须准确描述现有能力。
8. **历史消息与资源不是历史目录快照。** 资源接口为应用级 `/api/workspace`，未按会话／智能体选目录。以后切目录后如何解析旧消息中的相对图片／文件，是需确认的行为。
9. **停用不等于取消运行。** 当前只有 Run 取消语义，尚无智能体停用。默认智能体被停用、旧会话继续发送、等待审批的运行恢复、删除与历史保留，需要独立决定，不应隐式等同。
10. **已有研究是候选建议，不能视为规格。** `docs/research/agent-and-workflow-orchestration.md:119` 列出的参数、Skills、长期记忆与调试台并不对应现成产品能力；`:224` 的双栏工作台只是建议。

## 由现状得出的推断（未作产品决定）

- 修改默认智能体、修改某个档案、停用某个档案，都不能只换前端选择值：当前 `RunService` 与恢复协调器持有同一个 Graph。要兑现不同会话的不同配置，需要新的运行解析／装配边界；本报告不决定采用缓存、逐运行装配还是其他方案。
- 产品历史持久化与模型上下文持久化是不同事实。如果配置改用内存 checkpointer，重启后仍可能读到产品聊天历史，但不再持有重启前的模型 checkpoint。依据为独立的产品数据库与 `InMemorySaver` 分支；本轮未用重启实验验证。

## 测试存储与清理的补充核验

2026-10-31，用户提出测试仅使用内存 checkpoint 且历史不进数据库后，重新定向阅读代码，未运行产品测试：

- `checkpoint/provider.py:23` 的 memory 分支只替换 checkpoint 为 `InMemorySaver()`；`runtime/composition.py:96` 仍独立打开持久化 ChatStore，`:101` 将其传给事件接入。因此只改变 checkpoint 类型仍会保存产品会话事实。
- `runtime/runs.py:85` 开启事务，写入运行、运行事件与入口消息；生成内容继续经 `runtime/run_events.py:196` 写入 ChatStore。这些持久化与 checkpoint 是两条独立链路。
- `runtime/run_execution.py:279` 的取消流程先发布取消事实再发出协作停止信号，返回不保证 Graph 已退出；`:321` 的 drain 等待执行退出，随后关闭流并释放注册与接入状态。释放临时测试存储应晚于其使用者收尾，不能仅清前端列表。
- `runtime/lifecycle.py:49` 的应用关闭还会等待操作和后台工具。内置命令的同步 `subprocess.run`（`tools/builtin/filesystem.py:64`）、被等待的嵌套子 Agent 调用（`core/subagents.py:101`）和工具线程都不能仅凭请求取消就宣称已终止；已经发生的工具副作用不会随历史清除而撤销。

以上路径均以 `packages/harness/shikigen/` 为前缀。由此得出的设计建议是测试采用独立内存 checkpoint 与临时运行／事件状态，并有编辑器所属的清理生命周期；这是待实现的边界，不表示当前已有测试运行服务。

## 确认布局时可沿用的约束

- `frontend/design.md:297`：全局页面沿用 40px 应用栏、256／64px 主导航；会话历史属于聊天工作区，新智能体页面不必带会话历史。
- `frontend/design.md:299`：内容标题复用 56px 工具栏、24px 水平留白；14px 正文、15px 区域标题、12px 辅助行；详情按需覆盖显示。
- `frontend/design.md:188`：导航变化不清消息草稿、不取消运行、不重建 SSE。
- 工具页专属的 256px 工具目录与 7:5 配置／测试分栏是工具原型约束，不能直接推导为智能体页已确认布局。

以上只说明已有外壳与能力限制，没有替用户确定本期功能、发布／版本模型、是否加入调试台或最终布局。
