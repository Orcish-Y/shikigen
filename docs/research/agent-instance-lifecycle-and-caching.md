# 主流 Agent 实例生命周期：缓存复用 vs 按次创建

> 调查日期：2026-11-27。
> 范围：deer-flow（`bytedance/deer-flow`）、DeepSeek Harness（`deepseek-ai/deepseek-harness`）、OpenClaw（`openclaw/openclaw`）、Hermes（`NousResearch/hermes-agent`），并对照 Shikigen 当前实现。
> 方法：结合本地 `docs/research/` 已有核验记录与联网检索公开仓库资料；未在本地运行外部项目，未逐行拉取全部外部源码 commit，外部模块细节仅记录本次检索摘要及既有核验中明确出现的事实。

## 1. 核心结论

主流 Agent 系统通常**不是简单地“整颗 Agent 实例永久单例缓存”或“完全每次从零重建所有资源”**，而是分层处理：

- **真正需要复用和缓存的**：对话历史与断点状态（持久化在 Checkpointer / JSONL / SQLite）、底层重资源（HTTP 客户端、MCP 连接、Tool 注册表、Skill/Prompt 解析结果），以及模型供应商侧的 **Prompt KV Cache（前缀缓存）**。
- **Agent 执行实例本身的生命周期**则有三种主流模式：
  1. **按次装配、用完即丢（Per-Run / Per-Attempt）**：代表为 **Shikigen**、**OpenClaw**（embedded runner）、**deer-flow**（按 `RunnableConfig` 构造）。
  2. **按会话常驻内存（Session-Scoped Live Instance）**：代表为 **DeepSeek Harness**（`ctx.agents.create()` / `resume()` 返回 `AgentHandle` 驻留注册表直至 `dispose()`）。
  3. **按“会话 + 配置签名”缓存（Signature-Keyed Cache）**：代表为 **Hermes** 的 `GatewayRunner`（按配置签名命中 `_agent_cache`，配置或工具变化即重建；短命 CLI 则按次运行退出）。

---

## 2. 四个样本与 Shikigen 对照

| 项目 | Agent 实例生命周期 | 缓存 / 复用的部分 | 不缓存或重建触发条件 | 主要依据 |
| --- | --- | --- | --- | --- |
| **deer-flow** (`bytedance/deer-flow`) | `make_lead_agent(config)` 作为入口按每次请求的 `RunnableConfig` 装配并返回编译后的图（底层委托 `create_deerflow_agent` / LangChain `create_agent`） | Skill / System Prompt 解析使用 `@lru_cache`（带 `user_id`/配置维度与主动失效方法）；对话记忆通过 `thread_id` 交给 Checkpointer | 每次请求的 `configurable`（模型、plan mode、子 Agent 开关等）可动态改变中间件与工具装配 | [GitHub: bytedance/deer-flow](https://github.com/bytedance/deer-flow)（`backend/packages/harness/deerflow/agents/lead_agent/agent.py`）；既有调查 [agent-capabilities-and-management.md](agent-capabilities-and-management.md) |
| **DeepSeek Harness** (`deepseek-ai/deepseek-harness`) | **Session 级存活实例**：`ctx.agents.create()` / `resume()` 调用 `AgentFactory` 生成 `AgentHandle`，在 live registry 中常驻运行，直到显式 `await handle.dispose()` 或进程退出 | 内存态 `AgentHandle` 及其绑定 Session（含 inbox 队列、Cordis scope）；此外有磁盘投影缓存 `@deepseek-ai/dsh-session-projection-cache` 与 Provider 侧前缀缓存 | 存活中的 Agent 保留当时使用的 preset revision；仅在 `dispose()` 后重建或进程重启 `resume()` 时才切到最新定义 | [GitHub: deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)（`@deepseek-ai/dsh-agent`、`@deepseek-ai/dsh-agent-loop`、`@deepseek-ai/dsh-session-projection-cache`）；既有调查 [agent-capabilities-and-management.md](agent-capabilities-and-management.md#L31) |
| **OpenClaw** (`openclaw/openclaw`) | **按 Turn / Attempt 进程内构建并清理**：嵌入式 runner（`src/agents/pi-embedded-runner/run/attempt.ts`）通过 `createAgentSession()` 初始化本次执行的会话上下文，完成后执行清理/`dispose` | 持久化 Session transcript（JSONL）、可配置的服务端 Prompt Cache（`cacheRetention`）以及外部连接资源管理 | 每轮按最新状态与上下文窗口重新初始化运行帧与命名空间，避免跨轮状态污染与陈旧前缀 | [GitHub: openclaw/openclaw](https://github.com/openclaw/openclaw)；[OpenClaw Agent Loop](https://docs.openclaw.ai/concepts/agent-loop) |
| **Hermes** (`NousResearch/hermes-agent`) | **长驻网关按签名缓存，单次调用用完即毁**：`GatewayRunner` 维护 `_agent_cache`；CLI 单次调用则随调用结束退出 | `_agent_cache` 按 `_agent_config_signature` 复用 `AIAgent`；单请求/会话级缓存 OpenAI/Anthropic HTTP 客户端；`PromptCacheWarmer` 优化前缀 KV Cache | 当配置参数、模型路由或工具注册表 generation 变化导致签名不匹配时重建 `AIAgent`（并在退出时安全关闭缓存的 HTTP 客户端） | [GitHub: NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent)（`run_agent.py`、`gateway/`、`agent/prompt_cache_lifecycle/`） |
| **Shikigen（本项目）** | **按 Run / 恢复按需装配**：`AgentService.create_run_agent()` 每次运行或准备恢复审批时调用 `create_lead_agent()` 构建新图，运行结束即释放 | `ToolLibrary`、`ToolCatalog`、内建 `ToolRegistry`、`ChatStore`、`Checkpointer` 在 `Runtime` 启动时装配并长期复用 | 每次运行根据当前 `AgentConfiguration` 独立绑定模型、工具、审批策略（`tool_bindings`）与子能力；子 Agent 在 `task` 调用时按需构建 | [agents.py](../../packages/harness/shikigen/runtime/agents.py#L311-L366)、[composition.py](../../packages/harness/shikigen/runtime/composition.py#L61-L115) |

---

## 3. 为什么大多不直接“全局单例缓存一个 Agent”

1. **多配置与热修改隔离**：一旦产品允许用户在页面编辑系统提示词、切换模型、增删工具或停用某个智能体，每次运行或每次配置变动都可能需要完全不同的 Graph 拓扑与工具绑定。全局复用同一个实例容易出现串配置或旧工具绑定残留的问题（例如 Shikigen 早期也是启动时只创建一个 `create_lead_agent()` 实例，引入智能体管理后重构为每次运行调用 `AgentService.create_run_agent()`）。
2. **状态本身不在 Agent 对象里**：LangGraph / Agent Runner 的核心对话状态与中断恢复位置保存在 Checkpointer 或磁盘 Session 日志里，内存里的 Graph / Agent 对象本身通常是轻量编排壳（真正重的是模型 HTTP 连接、MCP 子进程、工具库和磁盘加载）。
3. **缓存“签名失效”的隐蔽 Bug**：即便像 Hermes `GatewayRunner` 这样按签名缓存，也必须小心处理动态字段（例如工具注册表递增的 `_generation` 或动态鉴权命令对象字符串化导致的签名抖动），否则仍会退化成每条消息重建，甚至意外重置内部轮次计数器。
4. **LLM 侧成本瓶颈在 KV Cache 而非对象实例化**：创建一次 Python/TS 的 Agent 对象开销通常在毫秒级；相比之下，保持 System Prompt、Tool Schema 前缀字节一致以命中模型供应商的 KV Cache 才是决定延迟与成本的关键（DeepSeek Harness、OpenClaw、Hermes 均重点围绕此做了专门机制）。

---

## 4. 对本项目的参考意义

- Shikigen 当前采用 **“Runtime 常驻共享基础设施（`ToolLibrary` / `ChatStore` / `Checkpointer`）+ Run 级按需装配执行图（`create_run_agent`）+ `task` 调用级按需构建子 Agent”** 的分层策略，与 deer-flow 和 OpenClaw 的按次装配思路一致，天然适合多智能体切换、配置修改即时生效和审批工具身份校验。
- 若未来图构建本身出现明显开销（例如大量工具 schema 转换或本地文件/Skill 扫描），优先缓存**底层资源与解析产物**（如工具定义、Skill 提示词缓存、HTTP/MCP 客户端连接），而不是把包含运行态绑定和策略的整个 `CompiledStateGraph` 做全局永久缓存；即使引入 `CompiledStateGraph` 缓存，也应采用 Hermes 式的**配置版本/签名键**并明确失效边界。
