# LangChain 当前版本与最新版本差异调查

> 调查日期：2026-11-22。范围：本项目锁定的 LangChain 1.3.14 到最新稳定版 1.5.2；仅采用官方 PyPI、官方仓库、发布说明和文档。未修改依赖或产品代码。

## 版本基线

当前版本由 `uv.lock` 与本地 `.venv` 交叉核对；最新版本按调查当天 PyPI 确认。各包独立发布，不应将它们的版本号横向比较。

| 包 | 项目当前 | 最新稳定版 | 一手来源 |
| --- | --- | --- | --- |
| langchain | 1.3.14 | 1.5.2（2026-11-18） | [PyPI](https://pypi.org/project/langchain/) |
| langchain-core | 1.5.1 | 1.8.4 | [PyPI](https://pypi.org/project/langchain-core/) |
| langchain-openai | 1.4.1 | 1.8.5 | [PyPI](https://pypi.org/project/langchain-openai/) |
| langchain-deepseek | 1.1.0 | 1.2.1 | [PyPI](https://pypi.org/project/langchain-deepseek/) |
| langchain-mcp-adapters | 0.3.2 | 0.3.2 | [PyPI](https://pypi.org/project/langchain-mcp-adapters/) |
| langgraph | 1.2.9 | 1.2.24 | [PyPI](https://pypi.org/project/langgraph/) |

LangChain 跨了 1.4、1.5 两个 minor。它仍属于 1.x；无需重新套用 0.x→1.0 的迁移清单。下文聚焦主包与直接影响项目的 core 契约，未穷举 provider 包的模型支持与每个 patch。

## 主要新增能力

| 首个版本 | 能力 | 意义与来源 |
| --- | --- | --- |
| 1.3.15 | `AgentMiddleware.trace_policy`；`wrap_tool_call(state_schema=...)` | 可控制 middleware tracing，并为工具包装声明状态结构。[发布说明](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.3.15) |
| 1.3.16 | `ContextEditingMiddleware` 自定义 `token_counter` | 使上下文编辑的预算计算适配模型或自己的计数逻辑。[发布说明](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.3.16) |
| 1.4.0 | `langchain.mcp.MCPAdapter` | MCP 适配进入主包，使用 `langchain[mcp]` 与 FastMCP，工具经 `list_tools()` 交给 agent；支持多种连接目标和 elicitation。命名空间仍为 beta。[发布说明](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.4.0)、[官方公告](https://www.langchain.com/blog/mcp-in-langchain-stateless-protocol-elicitation-and-more) |
| 1.4.5 | `SummarizationMiddleware(summarizer=...)` | 可替换摘要执行逻辑。[发布说明](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.4.5) |
| 1.4.6 | HITL 可选 per-call interrupts | 工具审批可按单次调用产生 interrupt。[发布说明](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.4.6) |
| 1.5.0 | `ModelRouterMiddleware`、`AutoModeMiddleware` | 前者由 decision model 驱动模型选择，后者由 decision model 判断工具风险；beta 能力，需显式传入 classifier。[发布说明](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.5.0)、[实现 PR](https://github.com/langchain-ai/langchain/pull/41766)、[路由 API](https://reference.langchain.com/python/langchain/agents/middleware/model_router)、[风险 API](https://reference.langchain.com/python/langchain/agents/middleware/auto_mode) |

重要修复包括：1.3.15 的摘要失败时保留历史、避免 HITL approval gate 静默放行、清除 checkpoint 多轮间残留的 `structured_response`；1.3.16 不再重试不可重试异常；1.4.4 摘要遇到 context overflow 可重试；1.4.10 将 middleware 内部模型调用排除出 `messages` stream；1.5.1 修复 warning filter 的竞态；1.5.2 给合成 HITL 工具消息加入来源 metadata。来源分别为 [1.3.15](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.3.15)、[1.3.16](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.3.16)、[1.4.4](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.4.4)、[1.4.10](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.4.10)、[1.5.1](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.5.1)、[1.5.2](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.5.2)。

## 弃用、移除与行为变化

1. **Python 3.10 支持移除**：LangChain 1.5.0、core 1.8.0 最低 Python 3.11；主包同时要求 core 至少 1.8.0。本项目使用 Python 3.12，不受 Python 下限影响。[LangChain 1.5.0](https://github.com/langchain-ai/langchain/releases/tag/langchain==1.5.0)、[core 1.8.0](https://github.com/langchain-ai/langchain/releases/tag/langchain-core==1.8.0)
2. **v3 工具参数流语义变化**：core 1.7.0 从 `block-delta` 累积快照改为 `tool-call-delta` 增量切片；core 1.6.13 起迭代 `ChatModelStream.tool_calls` 也得到新增的 args 切片。官方说明 `.tool_calls.get()` 和 `.output` 不变；自行读取原始事件的消费者需调整。[core 1.7.0](https://github.com/langchain-ai/langchain/releases/tag/langchain-core==1.7.0)、[消费者更新 PR](https://github.com/langchain-ai/langchain/pull/41246)
3. **旧 MCP 包停止积极维护**：官方仓库在 2026-09-17 归档，README 要求为持续开发、修复和支持迁移到 `langchain[mcp]`。0.3.2 仍是该包最新版本，不代表仍在演进。[官方仓库](https://github.com/langchain-ai/langchain-mcp-adapters)
4. **MCP 迁移有兼容成本**：`MultiServerMCPClient` 改为 `MCPAdapter`；`get_tools()` 改 `list_tools()`；配置转 `mcpServers`；interceptor 转 agent middleware。新适配器不直接提供旧的 prompts/resources/session 方法；错误、认证、elicitation 的接入方式也有调整。它是独立迁移任务，单纯升级 `langchain` 不会自动完成。[官方迁移指南](https://docs.langchain.com/oss/python/migrate/langchain-mcp-adapters)

不能把已有弃用误算作这次新增：`.text()` 在项目现装 core 源码中已标记自 1.0.0 弃用，当前代码已使用 `.text` 属性；`ToolErrorMiddleware`、`ToolRetryMiddleware` 也在项目当前版本已有。`create_react_agent`、旧 chains 移到 classic 等属于更早 1.0 迁移背景，并非此次 1.3.14→1.5.2 的差异。此处未发现应将项目全部 `create_agent` / middleware / `context_schema` 用法替换的发布依据。

## 对本项目的影响判断

- `core/loop.py` 已使用 `astream_events(version="v3", transformers=[CheckpointsTransformer])`。因此升级前应优先核对 `core/graph_events.py` 及前后端工具参数事件聚合，确认消费者按增量拼接，而非每次覆盖为完整参数。这是已确认存在上游变化的契约边界，不能仅凭版本号认定无影响。
- `core/agent.py` 使用 `create_agent`、middleware 与 `context_schema`，可受益于历史保留、结构化输出与 middleware streaming 的修复。ModelRouter / AutoMode 属于可选能力，无需为升级强制接入。
- MCP 仍使用 `MultiServerMCPClient`。旧包维护状态是最值得单独排期的演进事项；应评估现有连接管理、授权、interceptor、资源和提示词入口后再决定迁移方案。
- 调查只做静态源码与官方资料核对，未安装升级版、运行升级回归或证明完整兼容。provider 包、LangGraph checkpoint 恢复及并发行为尚未逐版本展开调查。

## 核验范围

已检查主包 1.3.15—1.3.18、1.4.0—1.4.10、1.5.0—1.5.2 的官方 release；关键 feature 另对照官方 API、实现 PR 或迁移文档。未发现此区间主包存在需要笼统描述为“大量旧 API 被移除”的依据；明确记录的是 Python 下限移除、core 流契约改变、旧 MCP 包维护停止与新适配器迁移差异。此结论不等同于对所有间接依赖的完整弃用审计。
