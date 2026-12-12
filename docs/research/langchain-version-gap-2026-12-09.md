# LangChain 升级差异与项目影响评估

> 核验日期：2026-12-09。基线来自根目录与 harness 的 pyproject.toml、uv.lock 和本地 .venv 安装元数据，三者一致。本次只调研并新增本文档，没有升级依赖、修改产品代码或操作 Git。

## 结论与版本目标

建议升级稳定版，并将“兼容升级”“MCP 入口演进”“接入新功能”分开进行。项目已经使用 create_agent、middleware、context_schema 和 v3 流，无需重做 0.x → 1.0 迁移。升级的主要成本是消息身份、审批私有扩展点、流与 checkpoint 恢复的验证。

| 包 | 当前锁定且已安装 | 调研时最新稳定版 | 官方来源 |
| --- | --- | --- | --- |
| langchain | 1.3.14 | 1.5.3，12 月 9 日发布 | [PyPI](https://pypi.org/project/langchain/)、[release](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.5.3) |
| langchain-core | 1.5.1 | 1.9.2，12 月 7 日发布 | [PyPI](https://pypi.org/project/langchain-core/)、[release](https://github.com/langchain-ai/langchain/releases/tag/langchain-core==1.9.2) |
| langchain-deepseek | 1.1.0 | 1.2.1 | [PyPI](https://pypi.org/project/langchain-deepseek/) |
| langchain-openai | 1.4.1，DeepSeek 的传递依赖 | 1.8.8 | [PyPI](https://pypi.org/project/langchain-openai/) |
| langchain-mcp-adapters | 0.3.2 | 0.3.2，仓库已归档 | [PyPI](https://pypi.org/project/langchain-mcp-adapters/)、[官方仓库](https://github.com/langchain-ai/langchain-mcp-adapters) |
| langgraph | 1.2.9 | 1.3.0 | [PyPI](https://pypi.org/project/langgraph/) |

这些包独立发布，版本号无需一致。最新版本清单也不是经过 resolver 验证的可安装组合；本次未执行依赖解析或安装。

LangChain 1.5.3 已提高 LangGraph 下限到 1.2.16，并放开 1.3，因此不能继续锁定 1.2.9。[发布说明](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.5.3)

如果选最新 LangGraph 1.3.0，它要求 checkpoint >=4.3.0,<5、prebuilt >=1.1.3,<1.2、sdk >=0.4.6,<0.5，当前分别为 4.1.1、1.1.0、0.4.2，需要一起解析；不能只更新主包。是否同时更新 sqlite saver，由其与 checkpoint 的依赖交集决定。[1.3.0 依赖声明](https://raw.githubusercontent.com/langchain-ai/langgraph/1.3.0/libs/langgraph/pyproject.toml)

## 值得关注的新功能

以下聚焦与本项目有关的增量，不穷举每个 patch 或其他 provider。

| 版本 | 新能力 | 对项目的价值与建议 |
| --- | --- | --- |
| LangChain 1.3.15 | AgentMiddleware.trace_policy；wrap_tool_call 可声明 state_schema | 可改善 middleware 可观测性和自定义状态声明；按需使用，不要求重写现有 middleware。[release](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.3.15) |
| LangChain 1.3.16 | ContextEditingMiddleware 支持自定义 token_counter | 长时运行时可按自己的预算清理上下文。它管理上下文容量，与现有 TokenTracker 的用量统计职责不同；值得后续接入。[release](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.3.16) |
| LangChain 1.4.0 | 内置 langchain.mcp.MCPAdapter，基于 FastMCP | 可替代旧 MultiServerMCPClient；需要 langchain[mcp]，命名空间仍为 beta。对旧启动配置入口有用，不能直接替代本项目管理工具生命周期的全部逻辑。[迁移指南](https://docs.langchain.com/oss/python/migrate/langchain-mcp-adapters) |
| LangChain 1.4.5 | SummarizationMiddleware 可传入 summarizer | 可自定义摘要策略，适合多轮 Goal 和长期任务。优先级高于自动模型路由，但启用前应设计摘要后 GoalEvaluator 的证据来源。[release](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.4.5) |
| LangChain 1.4.6 | HITL 可选 per-call interrupts | 可细化并行工具的审批粒度。当前审批协议对动作顺序、身份和恢复坐标有约束，升级先保留默认行为，另开功能任务。[release](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.4.6) |
| LangChain 1.5.0 | ModelRouterMiddleware、AutoModeMiddleware | 分别支持模型选择和模型参与的工具风险判断。前者可用于成本优化；后者需要明确的审批策略设计，不建议直接接管当前确定性 approve/reject 规则。该版本的新路由能力仍属 beta。[release](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.5.0) |
| Core 1.9.0 | BaseMessage 默认生成 lc_<uuid4> ID；提供忽略 ID 的消息比较辅助方法 | 有利于消息重放定位，但改变默认身份与序列化表现，是此次最重要的兼容边界之一。[release](https://github.com/langchain-ai/langchain/releases/tag/langchain-core==1.9.0) |
| Core 1.9.1 / 1.9.2 | tracer 区分 cancelled/interrupted；修复 ainvoke 取消后的模型 run 结束 | 改善 GoalEvaluator 等内部模型调用被取消时的追踪；不替代项目 Runtime 的终态结算。[1.9.1](https://github.com/langchain-ai/langchain/releases/tag/langchain-core==1.9.1)、[1.9.2](https://github.com/langchain-ai/langchain/releases/tag/langchain-core==1.9.2) |
| LangChain 1.5.3 | 内置 MCP 对停滞调用增加超时并向模型返回失败 | 对未来采用新 MCPAdapter 有益；现有直接 SDK 路径不会因升级主包自动获得该能力。[release](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.5.3) |
| DeepSeek 1.2.0 / 1.2.1 | LangSmith gateway 路由及相关 headers | 当前直接配置 provider/base_url 的调用没有因此必须迁移的证据。收益主要取决于是否采用 gateway。[1.2.0](https://github.com/langchain-ai/langchain/releases/tag/langchain-deepseek==1.2.0)、[1.2.1](https://github.com/langchain-ai/langchain/releases/tag/langchain-deepseek==1.2.1) |

此外，摘要失败保留历史、middleware 内部模型输出不进入用户消息流、不可重试异常不再重试等修复，对长期任务稳定性有价值。[1.3.15](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.3.15)、[1.3.16](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.3.16)、[1.4.10](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.4.10)

发布记录可能包含 monorepo 内其他包的提交：1.5.3 release 提到的 IncompleteStreamError 对应 PR 在 12 月 9 日合并，晚于 core 1.9.2 发布，不能据此说 core 1.9.2 已提供该功能。[PR #42321](https://github.com/langchain-ai/langchain/pull/42321)

工具搜索也需要区分：本地 1.3.14 已导出 ProviderToolSearchMiddleware，不能把它算作此次新增；开发版本中的 ToolSearchMiddleware 未确认进入 1.5.3 稳定版，不作为本次升级收益。[稳定版导出](https://raw.githubusercontent.com/langchain-ai/langchain/langchain==1.5.3/libs/langchain_v1/langchain/agents/middleware/__init__.py)

## 哪些地方必须变更或核验

### 1. 依赖声明与锁文件：确定需要变更

- 根目录 pyproject.toml 与 packages/harness/pyproject.toml 都声明了 langchain/langgraph，需要同步目标范围；core、deepseek 在 harness 声明。
- uv.lock 必须重新解析并保留完整的依赖差异。现有 >= 允许新版本，不表示 uv sync 会主动把锁文件更新到最新。
- 1.5 主包与新版 core 的 Python 下限是 3.11；项目 >=3.12 满足要求，无需改 Python 配置。[LangChain 1.5.0](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.5.0)

### 2. 审批私有扩展点：最高优先级核验，是否改代码取决于新签名

packages/harness/shikigen/core/approval.py 的 ToolIdentityApprovalMiddleware 继承 HumanInTheLoopMiddleware，覆写私有方法 _create_action_and_config，并写入 tool_reference、input_schema、tool_call_id 及子 Agent 的执行坐标。这比普通 middleware 的兼容风险更高。

升级时必须核对该方法的参数、返回值和调用时机；验证 approve/reject、多动作顺序、工具身份校验、子 Agent 暂停与恢复、过期审批拒绝。若上游不再走此方法或改变契约，必须适配，不能只证明 create_agent 能构建。本报告没有通过新版本运行证明该扩展点兼容。

已读取官方 reference 对应的固定 commit，方法签名仍与本项目覆写形状一致，返回 ActionRequest 与 ReviewConfig；但精确 1.5.3 tag 的该文件获取失败，因此只说明目前未确认签名破坏，不能算作目标版本的最终核验。[已读取源码](https://raw.githubusercontent.com/langchain-ai/langchain/ced9bdb1a8899516b6c541fc0e19ab5f349aa0ea/libs/langchain_v1/langchain/agents/middleware/human_in_the_loop.py)

### 3. 消息身份：必须验证，当前未确认需要改产品代码

core 1.9.0 的默认 ID 变化会进入 model_dump 等输出；model_copy 保留 ID，因此把复制的消息通过 add_messages 追加时可能替换原消息。加载已保存消息不会自动补 ID；显式 ID 的处理也不能简单改为忽略。[官方行为说明](https://github.com/langchain-ai/langchain/releases/tag/langchain-core==1.9.0)

项目已有保护：runtime/runs.py 为用户输入显式分配 ID；contracts/messages.py 将工具结果身份固定为 tool-result:<tool_call_id>；checkpoint/reader.py 也归一化工具结果 ID。这些规则应保留。

核验 core/graph_events.py 的“同 ID 不同内容即报错”、checkpoint/reader.py 的合并、GoalMiddleware 自动创建的提醒消息、测试模型重复返回同一 AIMessage 的行为。重点验收：增量与最终消息身份一致、重放不重复入库、新轮次不覆盖旧消息、旧 checkpoint 仍可恢复。若只有测试依赖 id=None，应调整该测试的真实契约，不要全局关闭新 ID 或放宽产品去重规则。

### 4. v3 流：必须回归，目前没有证据要求改前端参数拼接

core 1.7.0 将原始工具参数流改为 tool-call-delta 切片；1.6.13 起 ChatModelStream.tool_calls 迭代也改为切片。[官方说明](https://github.com/langchain-ai/langchain/releases/tag/langchain-core==1.7.0)

当前 core/loop.py 使用 astream_events(version="v3", transformers=[CheckpointsTransformer])。但 core/graph_events.py 只投影文本增量，完整工具参数取自根 values 内 AIMessage.tool_calls；代码搜索没有发现消费 block-delta 参数快照或迭代 ChatModelStream.tool_calls 的路径。因此不应预先要求前端改为增量拼接。

仍需验证文本事件结构、根/子图 namespace、完整消息顺序、暂停 checkpoint、取消时的部分消息收尾。若实际升级流结构不兼容，再在 GraphEventAdapter 边界适配。

### 5. MCP：旧依赖应安排退出，但不与主包升级强绑定

旧适配器仓库已于 2026-09-17 归档。[官方仓库](https://github.com/langchain-ai/langchain-mcp-adapters)

当前存在两条不同路径：

- core/mcp_loader.py → core/tool_assembly.py：旧启动配置路径，使用 MultiServerMCPClient、get_tools(server_name=...) 和 tool_name_prefix。create_lead_agent 的兼容构建入口仍可到达；不能直接删除旧依赖。
- tools/mcp/sessions.py、execution.py：工具库路径直接持有 mcp.ClientSession，保留原始结果、structuredContent、输出校验、错误分类和取消清理。它不依赖 langchain-mcp-adapters 的工具转换。

若迁移旧路径，除类名与 get_tools→list_tools 外，还要核对 MCPAdapter 的 async context 生命周期、多服务配置、工具前缀、单服务失败隔离与重试。旧 prompts/resources/session 接口也不是一一对应。[迁移指南](https://docs.langchain.com/oss/python/migrate/langchain-mcp-adapters)

建议先明确是否继续支持旧启动配置，再决定迁到新 MCPAdapter 还是接入现有工具库。直接 SDK 路径不必为此次升级引入 FastMCP；若采用新适配器，要单独解析它与现有 mcp>=1.29,<2 的兼容交集。

### 6. Provider、用量与持久化：定向验证后决定是否适配

- core/model.py 的 init_chat_model、provider、base_url 目前没有必须替换的发布依据。
- callback_handler/token_tracker.py 读取 usage_metadata，回退到 llm_output.token_usage；应以 DeepSeek 的实际普通调用、流式调用和内部 GoalEvaluator 调用核对不漏计、不重复计，不能仅靠 fake model 证明 provider 兼容。
- checkpoint/provider.py 使用 AsyncSqliteSaver；json_checkpointer.py 实现 BaseCheckpointSaver。即使未发现明确要求迁移数据库，也必须使用升级前生成的 checkpoint 验证升级后读取、恢复、pending writes 与审批恢复；新版本新建空库通过不等于兼容。
- OpenAI 1.8.8 对 Responses 工具 strict 未设置时显式发 false。对使用该 API 的路径才有直接影响，DeepSeek Chat Completions 路径不能照搬该结论。[release](https://github.com/langchain-ai/langchain/releases/tag/langchain-openai==1.8.8)

## 推荐执行顺序与完成条件

1. 单独进行兼容升级：以 langchain 1.5.3、core 1.9.2、deepseek 1.2.1、openai 1.8.8 为候选；LangGraph 至少 1.2.16，若采用最新 1.3.0，纳入其 checkpoint/prebuilt/sdk 依赖变化。锁文件解析后再确认最终版本组合。
2. 优先适配被证实变化的审批扩展点和消息/流边界，保持现有产品协议；不顺带接入 AutoMode、per-call 审批或改写 Runtime。
3. 验证通过后结束升级任务，再单独处理 MCP 旧入口；新增能力优先排上下文编辑与摘要，其次模型路由，自动风险审批最后评估。

风险等级：实际升级按高风险验证，因为涉及 Runtime、消息身份、取消、checkpoint 及审批恢复。此次仅新增调研文档属于低风险，不安装依赖或运行回归。

升级后的最小必要验证范围：

- 静态：uv run ruff check .；uv run ty check。
- 模块：test_agent_factory、test_graph_events、test_message_contract、test_loop、test_goal_middleware、test_token_tracker、test_run_usage。
- 恢复与结算：test_approval_pause、test_approval_resume、test_recovery、test_json_checkpointer、test_sqlite_checkpointer、test_cancel_partial_message、test_failure_partial_message、test_run_event_consistency。
- 子 Agent：test_task_tool、test_fixed_subagents_api 与涉及委派审批的测试。
- MCP：保留旧路径则运行 test_mcp_loader；若依赖解析更新 MCP SDK/FastMCP，追加 test_mcp_tool_api、test_mcp_http_api。
- 集成：使用旧版本生成的 SQLite/JSON checkpoint 验证新版恢复；一次真实 provider 的文本流、工具调用与 usage 冒烟。由于底层消息与执行依赖跨模块复用，模块通过后执行现有后端 unittest 全量：uv run python -m unittest discover -s tests。前端构建和原生桌面验收按实际受影响路径选择。

执行测试时从仓库根目录按现有 unittest discover 约定选择文件；由 gpt-6-luna、max 测试子 Agent 做最终验证并报告命令、通过/失败/跳过数量与覆盖缺口。上述是后续升级的验收建议，本次均未执行，也不代表新版已经兼容。

## 与 11 月 22 日旧报告的差别

本次确认主包最新稳定版已由 1.5.2 变为 1.5.3，core 已到 1.9.2，新增消息默认 ID 风险；LangGraph 最新为 1.3.0，主包升级也明确要求提高其最低版本。旧报告对 v3 工具参数消费者的提醒在当前代码下可以进一步收敛：目前取完整工具参数，不应直接认定前后端都需要迁移。MCP 也已区分旧配置入口与直接 SDK 工具库路径。
