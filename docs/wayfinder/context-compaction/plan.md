# 上下文压缩首版开发方案

2026-12-21 更新。最新 checkpoint 保存模型接下来使用的摘要和近期原文，业务数据库保存完整聊天历史和工具记录。主 Agent 和固定子智能体支持自动压缩，用户也可以在聊天页手动压缩空闲会话。决策来源见[首版决策地图](map.md)和[官方摘要中间件接入决议](tickets/003-official-summarization.resolution.md)。

## 旧计划评审

- 当前项目锁定 LangChain 1.5.3、Core 1.9.2、LangGraph 1.3.0 和 DeepSeek 1.2.1。沿用这组依赖，MCP 迁移与模型路由改造另行安排。当前分支已移除 Goal 自动续跑。 [旧报告](../../research/langchain-version-gap-2026-12-09.md#推荐执行顺序与完成条件) · [锁文件](../../../uv.lock#L554)
- 官方中间件通过 `abefore_model` 替换图状态中的消息列表，适合直接保存压缩后的上下文。项目需要处理完整输入估算、当前任务原文、运行事件、聊天消息过滤和结算校验。 [官方源码](https://github.com/langchain-ai/langchain/blob/langchain%3D%3D1.5.3/libs/langchain_v1/langchain/agents/middleware/summarization.py) · [运行一致性校验](../../../packages/harness/shikigen/runtime/run_consistency.py#L16)

## 触发和保留频次

创建 Agent 时读取运行配置。自动压缩开启且模型容量已知时，装配继承自 `SummarizationMiddleware` 的中间件。主 Agent 与固定子智能体分别使用自己的执行模型、系统指令和实际工具列表。自动压缩沿用当前 Run 对会话的占用。 [主图装配](../../../packages/harness/shikigen/core/agent.py#L155) · [子图装配](../../../packages/harness/shikigen/core/subagents.py#L150)

```mermaid
flowchart TD
    A[加载会话并追加用户消息] --> B{已装配摘要中间件}
    B -->|否| G[调用对话模型]
    B -->|是| C{达到阈值且有安全切点}
    C -->|否| F{请求可发送}
    C -->|是| D[记录开始事件并生成摘要]
    D --> E{摘要有效且请求变小}
    E -->|是| S[记录压缩成功并返回消息更新]
    E -->|否| T[记录失败或未采用并沿用原上下文]
    S --> F
    T --> F
    F -->|是| G
    F -->|已知超限| X[报告上下文超限]
    G --> H{模型请求工具}
    H -->|否| J[回复并结束]
    H -->|是| K{需要审批}
    K -->|否| L[执行工具]
    K -->|是| M[暂停并等待审批]
    M -->|批准| L
    M -->|拒绝| N[写入拒绝结果]
    L --> O[收齐本组工具结果]
    N --> O
    O --> B
```

1. **每次对话模型调用前检查。** 本轮用户消息已在图状态中。每组工具结果返回后都重新检查，审批恢复时先处理审批决定，再在下一次对话模型调用前检查。等待审批期间保持暂停。
2. **按有效输入预算的 80% 触发。** 从总窗口扣除本次输出预留，再与供应商明确声明的独立输入上限取较小值。按字段实际含义扣除一次。装配时把系统指令和工具定义的估算开销计入预算判断，消息列表中已有的摘要只计一次。累计用量单独统计。 [Token 估算接口](https://reference.langchain.com/python/langchain-core/messages/utils/count_tokens_approximately)
3. **按最近 20 条消息保留原文。** 使用 `keep=("messages", 20)` 和官方工具配对逻辑。切点落在一组并行工具结果中时，向前保留整组请求和结果。主 Agent 保留当前用户请求，固定子智能体保留本次委派任务。下一步需要的工具组和未完成的工具组保留原文，保留消息可能超过 20 条。保留供应商所需的消息 ID、工具参数和适用的 `reasoning_content`。 [DeepSeek 思考模式](https://api-docs.deepseek.com/guides/thinking_mode/#tool-calls)
4. **没有安全切点时按实际容量决定。** 例如只有少数几条大消息，即使达到触发线，保留策略也可能使可压缩区间为空。请求仍在窗口内就继续，最终请求超出已知上限则明确报告上下文超限，历史保留完整工具结果。

## 摘要状态和 checkpoint

- 摘要模型复用当前执行模型，使用官方默认 `summary_prompt` 和 `summarizer`，设置 `trim_tokens_to_summarize=None` 关闭预先裁剪。每次对话模型调用前最多发起一次压缩流程，允许官方在流程内重试，外层限制总等待时间。官方遇到上下文超限时仍可能删去输入中段后重试，验收时检查长输入下关键事实是否保留。 [官方参数与重试说明](https://reference.langchain.com/python/langchain/agents/middleware/summarization/SummarizationMiddleware)
- 重新估算压缩后的完整请求。摘要有效且请求缩小时，采用官方返回的消息替换操作，最新 `messages` 包含一条摘要和保留的原文。后续运行直接从这份列表继续，下一次压缩把已有摘要和较早的原文一起总结。原始业务消息继续保存在聊天历史中。
- 执行循环通过 `AgentRunContext.append_event` 提供通用事件写入接口。中间件为每次压缩创建独立的记录器，主图在返回消息更新前记录结果。LangGraph 沿用默认的异步保存方式，对话模型可直接使用更新后的图消息。保存失败由运行错误流程处理，保留已记录的摘要生成结果。对话模型随后失败或运行取消时，已经保存的压缩结果仍可复用。 [执行循环](../../../packages/harness/shikigen/core/loop.py#L115) · [终态收尾](../../../packages/harness/shikigen/checkpoint/finalization.py#L58)
- 主图只处理自己可见的消息。每次委派使用独立的子图 checkpoint，父图只看到委派请求及返回结果。审批恢复时按当前配置装配执行图，已保存的摘要仍可复用。核对原中断和直接委派来源，仍需审批时核对工具调用 ID。 [审批恢复](../approval-recovery/simplification-plan.md)
- 主 Agent 首先只压缩以往轮次，保留整个当前 Run。支持同轮压缩时，再调整运行结算和下一次发送前的校验。允许成功压缩移除已提交的早期工具组，继续核对保留消息的身份和内容、终态标记及待执行任务。手动压缩后的根快照也要通过该校验。 [结算校验](../../../packages/harness/shikigen/runtime/run_consistency.py#L46) · [下一次发送](../../../packages/harness/shikigen/runtime/runs.py#L117)

## 配置和观察

- 智能体编辑页保存「自动压缩」开关，新建及缺字段的旧配置默认开启。固定子智能体继承开关。关闭后，后续执行图跳过摘要中间件，已有摘要仍随 checkpoint 加载。容量未知时跳过该模型的自动压缩。 [设置决议](tickets/002-auto-compaction-setting.resolution.md)
- 只有主图会向 `run_events` 追加 `compaction` 事件。子图的摘要调用只计入 Run 用量。一次流程共用一个 `compaction_id`，每条事件有独立的 `event_key`。开始与结果分开写入，内部重试归入同一流程。记录估算量、结果或必要的错误原因。摘要正文仅保存在 checkpoint 中。
- 运行事件查询、SSE、前端协议解析和运行详情共同支持新分类。重放时按事件顺序还原，压缩事件与聊天消息分开展示。 [持久事件](../../../packages/harness/shikigen/contracts/events.py#L93) · [事件转换](../../../app/run_contract.py#L118) · [前端校验](../../../frontend/src/run-protocol.ts#L80) · [运行事件面板](../../../frontend/src/components/RunEvents.tsx)
- 沿用官方内部调用的流过滤。官方还会把摘要包装成 `HumanMessage`，在 `GraphEventAdapter.messages` 转换为业务消息之前，根据 `additional_kwargs` 中的 `lc_source="summarization"` 跳过它。过滤需覆盖首次生成、后续加载、重启和关闭开关后的运行。`TokenTracker` 按实际调用统计供应商报告的用量，避免重复入账。 [消息转换](../../../packages/harness/shikigen/core/graph_events.py#L73) · [用量回调](../../../packages/harness/shikigen/callback_handler/token_tracker.py)

| 运行事件 | 写入时机 |
| --- | --- |
| `compaction_started` | 确定有可压缩的历史，即将调用摘要模型 |
| `compaction_completed` | 摘要有效且完整请求缩小，在返回消息更新前记录 |
| `compaction_unchanged` | 生成了有效摘要，但完整请求没有缩小，沿用原上下文 |
| `compaction_failed` | 摘要生成失败、超时、结果无效或生成期间取消。生成失败时，若原请求仍可发送则继续 |

## 手动入口和最小锁机制

聊天页通过 `POST /api/threads/{thread_id}/compact` 压缩空闲会话的根快照。手动入口复用消息保留、摘要生成和结果校验，允许低于自动阈值时运行。开关关闭或模型容量未知时仍可使用，未知容量采用保守输入预算和时限。会话所属智能体已停用时拒绝请求，历史仍可阅读。 [会话路由](../../../app/routes/thread.py)

1. 在现有会话锁内核对空闲和结算状态，登记操作并记录源根 checkpoint ID。运行中、等待审批、终态收尾中或已登记压缩时返回 `409`。
2. 在锁外调用摘要模型。登记期间，同会话发送及重复压缩返回 `409`，其他会话照常运行。聊天页按会话维护「压缩中」提示、按钮和草稿。
3. 重新持锁复核空闲状态和源快照 ID，用压缩后的消息列表保存后继快照，保留上一 Run 的结算标记且无待执行任务。所有退出路径清理登记。超时或保存失败后可以重试。 [会话锁](../../../packages/harness/shikigen/runtime/runs.py#L91) · [快照写入](../../../packages/harness/shikigen/checkpoint/finalization.py#L58)

保存成功返回 `200 compacted` 和压缩前后的估算量。无快照、无安全切点或请求未缩小时返回 `200 unchanged` 及原因。手动操作通过 HTTP 返回结果和本次用量，独立于 Run 及其事件。切换会话后，反馈仍归属发起会话。

## 开发顺序与验收

| 开发票 | 前置工作 | 完成条件 |
| --- | --- | --- |
| 01 主 Agent 自动压缩长会话 | 可直接开始 | 旧轮次压缩、异步保存、运行事件查询与展示、聊天过滤、失败回退和用量统计贯通。 |
| 02 同一轮长工具链压缩后继续执行 | 主 Agent 自动压缩 | 同轮压缩、连续摘要、工具配对、结算校验、同配置审批恢复、取消和重启通过。用真实 DeepSeek 思考模式验证中文和大工具结果。 |
| 03 在智能体编辑页控制自动压缩 | 主 Agent 自动压缩 | 验证新旧配置默认值、保存重读、动态装配和关闭后复用已保存摘要。 |
| 04 固定子智能体独立压缩并恢复委派 | 长工具链、智能体设置 | [验证小窗口先触发、并行委派隔离和审批恢复](subagent-auto-compaction-design.md)。子图不写压缩事件，用量计入所属 Run。 |
| 05 在聊天页手动压缩空闲会话 | 长工具链 | 验证锁内登记和复核、同会话冲突、跨会话并行、失败重试、手动压缩后立即发送和草稿保留。 |

本地 PRD 和五张开发票在 `.scratch/context-compaction/`。优先通过 HTTP、SSE、文件型 SQLite 和可记录请求的模型替身验收，再做相关前端协议和 DOM 测试。Runtime 与持久化改动按[仓库验证约定](../../../AGENTS.md)进行高风险验证。

已有本地探针核对了工具返回后重新检查、官方摘要消息标记，以及同步写入后从另一连接读取状态。完整产品流程、运行事件重放和真实供应商验收留在对应开发票中。
