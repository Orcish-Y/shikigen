# 主流 Agent 的自动上下文压缩

调查日期为 2026-12-09。开源样本以当日上游默认分支为准，Claude Code 以当前官方文档为准。

## 触发阈值与保留策略

| Agent | 自动触发阈值 | 检查时机与压缩结果 |
| --- | --- | --- |
| DeepSeek Harness | `compaction-basic` 插件启用后，默认取 `floor(min(0.80 × W, W − O − 65,536))`。`W` 是当前路由模型的上下文窗口，`O` 是当前请求的有效输出上限，65,536 是可配置的额外预留。 | 每个 `agent/pre-step` 在推导请求前检查。可先裁剪过大的工具结果，仍超阈值才总结最旧的一段。最近原文的默认预算是 `(W − O) × 16%`。供应商确认超窗时可压缩并重试，默认最多重试一次。 [插件文档](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/compaction-basic/README.md) |
| OpenClaw | 内置策略取 `min(0.85 × W, W − 输出预留)`。 | 每次模型请求前估算，覆盖同一 turn 内已完成的工具轮。自动请求前压缩每个 turn 最多一次。原会话继续保存，模型看到 checkpoint 和近期原文，默认至少保留 20,000 token 的近期消息，并让工具调用和结果成对。供应商拒绝过长请求时，另有压缩一次再重试一次的路径。 [触发规则](https://docs.openclaw.ai/concepts/compaction#when-compaction-runs) · [保留策略](https://docs.openclaw.ai/concepts/compaction#what-the-checkpoint-holds) |
| Hermes Agent | `compression.threshold` 全局默认 `0.50`，窗口小于 512K 时将比例下限抬到 `0.75`。部分 Codex OAuth 路由默认抬到 `0.85`。可配置模型级比例与绝对上限，较小的摘要模型也可能进一步降低实际触发线。 | 有调用前估算和响应后的实际 `prompt_tokens` 检查。默认 `lean` 留下近期原文和至少一条最近的真实用户消息，已压缩记录在同一会话归档并可检索。 [压缩配置](https://hermesagent.com/docs/developer-guide/context-compression-and-caching#parameter-details) · [计数与压缩效果源码](https://github.com/NousResearch/hermes-agent/blob/main/agent/context_compressor.py#L2547-L2587) |
| Codex CLI | 默认 `total` 范围下，取已解析模型窗口的 `90%` 与模型或配置给出的 `model_auto_compact_token_limit` 中较小者。界面或其他预算逻辑使用的 `usable_context_window` 有单独算法。 | 在 turn 入口和还需继续执行的回合中检查。可选回合结束后压缩阈值，默认关闭。当前活跃上下文计数结合最近一次上报的 `total_tokens` 与其后新增内容的估算。 [窗口与阈值源码](https://github.com/openai/codex/blob/main/codex-rs/protocol/src/openai_models.rs#L518-L562) · [循环源码](https://github.com/openai/codex/blob/main/codex-rs/core/src/session/turn.rs#L737-L815) · [计数源码](https://github.com/openai/codex/blob/main/codex-rs/core/src/context_manager/history.rs#L1323-L1348) · [配置参考](https://learn.chatgpt.com/docs/config-file/config-reference) |
| Claude Code | 随模型与环境选择压缩窗口。当前原生 1M 模型的一种常见默认值是 `auto` 窗口 400K，实际约 367K 开始压缩。手动设为 1M 时，官方示例约 967K 开始压缩。部分型号、网关、云端及闲置会话有各自规则。 | 接近压缩窗口时自动总结。保留请求和关键代码片段，早期细节可能丢失。支持用 `/compact` 指定摘要重点。官方公开资料描述了用户能观察到的阈值和保留行为。 [默认阈值](https://code.claude.com/docs/en/model-config#default-auto-compact-thresholds) · [上下文行为](https://code.claude.com/docs/en/how-claude-code-works#the-context-window) |
| DeerFlow | 仓库随附的 `config.example.yaml` 启用摘要，配置绝对阈值 32,000 tokens，80% 是注释中的可选设置。当前工厂用执行模型声明的 `context_window` 算比例。 | 每次模型调用前检查消息历史与已有摘要。近期原文保留预算与触发值单独配置，示例留最近 10 条。保留当前用户请求。摘要写进 checkpoint 的 `summary_text`，后续请求把它投影到模型上下文。 [随附配置](https://github.com/bytedance/deer-flow/blob/main/config.example.yaml#L2390-L2439) · [工厂源码](https://github.com/bytedance/deer-flow/blob/main/backend/packages/harness/deerflow/agents/middlewares/summarization_middleware.py#L1322-L1359) · [保留逻辑](https://github.com/bytedance/deer-flow/blob/main/backend/packages/harness/deerflow/agents/middlewares/summarization_middleware.py#L1085-L1126) |

DeerFlow 的示例注释仍写着比例按摘要模型计算。这里以当前工厂和专题文档为准，两者都把窗口绑定到执行模型，并允许单独配置摘要模型。 [示例注释](https://github.com/bytedance/deer-flow/blob/main/config.example.yaml#L2411-L2420) · [DeerFlow 专题文档](https://github.com/bytedance/deer-flow/blob/main/backend/docs/summarization.md)

## 对阈值的几个具体观察

- **比例很常见，实际触发线还取决于预留。** 以 DeepSeek Harness 为例，如果 `W = 262,144`、`O = 32,768`，额外预留仍是 65,536，则触发线是 163,840，即窗口的 62.5%。OpenClaw 同样同时检查百分比和输出预留。 [DeepSeek Harness 配置说明](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/compaction-basic/README.md) · [OpenClaw 触发规则](https://docs.openclaw.ai/concepts/compaction#when-compaction-runs)
- **上次返回的用量可以当作计数基准。** DeepSeek Harness 在模型路由和请求组成相符等条件下用最近一次成功调用的供应商用量作基准，对新增或被移除的内容作估算调整，条件不满足就估算当前请求。Codex CLI 也估算上次上报之后新增的内容。工具定义、系统指令等固定开销同样占用窗口，OpenClaw 的上下文报告会列出这些项目。 [DeepSeek Token Meter](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/token-meter.md) · [Codex 计数源码](https://github.com/openai/codex/blob/main/codex-rs/core/src/context_manager/history.rs#L1323-L1348) · [OpenClaw 上下文报告](https://docs.openclaw.ai/concepts/context)
- **工具轮之间的检查有独立价值。** 单次请求之后新产生的工具结果可能让下一次请求越线。DeepSeek Harness、OpenClaw 和 Codex CLI 都在 Agent 执行期间设有检查点。触发线决定何时压缩，保留预算决定压缩后还带多少原文。 [DeepSeek Harness 触发规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/compaction-basic/README.md#automatic-triggers-and-overflow-recovery) · [OpenClaw 触发规则](https://docs.openclaw.ai/concepts/compaction#when-compaction-runs) · [Codex 循环源码](https://github.com/openai/codex/blob/main/codex-rs/core/src/session/turn.rs#L737-L815)

## Shikigen 接入设计

下文描述 Shikigen 首版的实现计划。首版压缩发给模型的上下文，原始图消息继续用于结算和审批。主 Agent 和子 Agent 在每次请求对话模型前检查整次输入，包括同一 Run 内工具返回后和审批恢复后的下一次调用。已保存的空闲会话也可从聊天页手动压缩。项目计算预算和保留目标，LangChain 的 `SummarizationMiddleware` 负责选择安全切点、通过项目提供的 `summarizer` 生成摘要并返回保留的原消息。 [主 Agent 装配](../../packages/harness/shikigen/core/agent.py) · [子 Agent 装配](../../packages/harness/shikigen/core/subagents.py) · [LangChain 摘要中间件](https://reference.langchain.com/python/langchain/agents/middleware/summarization/SummarizationMiddleware)

### 官方触发与保留参数

`trigger` 决定何时尝试摘要，`keep` 决定原样保留多少近期历史。`trigger` 默认为 `None`，需要显式配置才会自动触发。官方示例里的 `trigger=("tokens", 4_000)` 是示例选用的触发线。`ContextSize` 是两者都使用的度量类型，可用 `("messages", N)`、`("tokens", N)` 或 `("fraction", p)`。`TriggerClause` 为同一触发条件指定多个门槛，字典内所有门槛都要满足，触发列表中的任一条件满足即可。 [官方示例](https://docs.langchain.com/oss/python/langchain/middleware/built-in#summarization) · [ContextSize 类型](https://reference.langchain.com/python/langchain/agents/middleware/summarization/ContextSize)

`trigger=("fraction", 0.8)` 取传给 `SummarizationMiddleware(model=...)` 的模型配置 `profile["max_input_tokens"]` 的 80%。该字段为 1,000,000 时，触发线是 800,000。单独指定 `summarizer` 时，比例仍按 `model` 的配置计算。LangChain 直接估算图内消息，还会参考同供应商上一条模型回复上报的总用量。Shikigen 在调用中间件前估算整次请求的输入量，计入系统提示词和工具定义，并根据有效输入预算确定触发线。固定条数保留直接用 `keep`，按调用次数保留时才需要换算消息条数。 [LangChain 1.5.3 触发逻辑](https://github.com/langchain-ai/langchain/blob/8e4aab1e6fb2017a801324e97f1ec2fd50be29d2/libs/langchain_v1/langchain/agents/middleware/summarization.py#L676-L745) · [SummarizationMiddleware 参数](https://reference.langchain.com/python/langchain/agents/middleware/summarization/SummarizationMiddleware)

### 自动触发按整次输入估算

```text
触发线 = floor(min(0.80 × 模型总窗口, 有效输入上限 − 额外预留))
整次输入估算值 ≥ 触发线时，尝试压缩
```

- **容量跟随本次执行模型和供应商路由。** 从总窗口扣除本次输出额度后，如果供应商声明了独立的输入上限，再取较小值作为有效输入上限。额外预留吸收估算误差和请求波动。总窗口为 1,000,000 时，只要有效输入上限扣除额外预留后仍至少有 800,000 token，整次输入估算达到 800,000 token 就尝试压缩。如果扣除预留后只剩 770,000 token，就在 770,000 token 尝试压缩。 [DeepSeek Harness 阈值公式](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/compaction-basic/README.md) · [执行模型装配](../../packages/harness/shikigen/runtime/agents.py)
- **每次重新估算即将发送的请求。** 在 `awrap_model_call` 中取得已经组装好的 `ModelRequest`，估算最终消息、系统提示词和工具 schema。请求先应用已有摘要，再计算这次是否需要进一步压缩。LangChain Core 的 `count_tokens_approximately` 提供估算，历史 `usage_metadata` 用于校准，`TokenTracker` 统计实际调用用量。主、子 Agent 使用同一开关和触发公式，各自按实际模型与工具估算。 [ModelRequest](https://reference.langchain.com/python/langchain/agents/middleware/types/ModelRequest) · [LangChain Core 计数函数](https://reference.langchain.com/python/langchain-core/messages/utils/count_tokens_approximately) · [TokenTracker](../../packages/harness/shikigen/callback_handler/token_tracker.py)
- **自动压缩跟随智能体设置，默认开启。** 在智能体编辑页提供「自动压缩」开关，随该智能体配置保存。新建智能体和缺少此字段的已有智能体均默认开启，子 Agent 继承当前智能体的开关。首版由运行时按上述公式计算触发线，阈值不可调整。缺少计算所需的模型容量时，跳过该请求的自动触发判断，空闲会话仍可手动压缩。关闭开关只停止自动触发，已存摘要仍用于后续模型请求。生成摘要的模型调用使用独立预算。 [智能体配置](../../packages/harness/shikigen/contracts/agents.py) · [智能体编辑页](../../frontend/src/components/agents/AgentEditor.tsx)
- **压缩后重新估算。** 只提交有效且缩小上下文的摘要。一次模型请求至多压缩一次，同一个 Run 的后续请求可以再次触发。官方保留的消息和本次新增输入本身超过已知有效输入上限时，报告上下文超限。需要限制单个工具输出时，在工具结果进入模型前处理。

### 以本次请求之前最近三次模型调用为保留目标

```text
[系统提示词，旧历史摘要，近期调用及其消息，本次新增消息]
```

- **每次调用保留当时新增的 prompt 消息和模型返回。** 原始 prompt 往往已经带上此前的历史和系统提示词。调用边界记录输入新增到哪条消息、模型响应追加了哪些消息。按时间顺序用消息身份去重，系统提示词只放一次。本次新增消息包括新用户消息，也包括上次模型返回之后才出现的工具结果。手动压缩使用同一规则，当前没有新增消息时最后一段为空。子 Agent 的调用次数和历史按自己的执行图计数，摘要模型的调用单独统计。
- **较早历史进入摘要。** 一次模型请求成功后记录它的消息边界，保留窗口跟随最近三个有效响应。旧 checkpoint 缺少调用边界时，从能够识别的真实模型响应保守恢复，无法划分时保留原文。保留窗口之前已经被压缩的内容从现有摘要继承，尚未压缩的内容加入这次摘要。若仍在执行的用户请求已落在窗口前，将其原文作为摘要内的固定字段保留。两次压缩之间新增的调用继续按原顺序追加，覆盖位置只在成功生成新摘要后前移。
- **把最近三次调用转成官方保留参数。** 每次压缩计算从最近三次调用的第一条消息到当前请求新增消息末尾的数量，设置为这次调用的 `keep=("messages", N)`。自动入口先根据整次输入决定是否压缩，手动入口直接进入同一逻辑，两者在消息副本上用 `trigger=("messages", 1)` 调用官方 `abefore_model`。使用中间件返回的摘要和实际保留尾部。覆盖边界根据实际返回的第一条保留原消息确定。 [LangChain 1.5.3 中间件源码](https://github.com/langchain-ai/langchain/blob/langchain%3D%3D1.5.3/libs/langchain_v1/langchain/agents/middleware/summarization.py)

### 摘要请求的输入预算

触发后，LangChain 先按 `keep` 和安全切点分出近期原文，再从较早的历史中选取摘要输入。`trim_tokens_to_summarize` 默认给这段旧消息 4,000 token 的裁剪预算。它与 `trigger` 独立，摘要提示词和摘要输出另计。例如 `keep=("messages", 20)` 时，20 条是近期原文的保留目标。旧段超过裁剪预算时，LangChain 优先选取靠近切点的旧消息，被裁掉的部分会跳过本次摘要。 [LangChain 1.5.3 默认值](https://github.com/langchain-ai/langchain/blob/8e4aab1e6fb2017a801324e97f1ec2fd50be29d2/libs/langchain_v1/langchain/agents/middleware/summarization.py#L113-L116) · [裁剪逻辑](https://github.com/langchain-ai/langchain/blob/8e4aab1e6fb2017a801324e97f1ec2fd50be29d2/libs/langchain_v1/langchain/agents/middleware/summarization.py#L1022-L1040)

Shikigen 首版显式设置 `trim_tokens_to_summarize=None`，跳过上述裁剪，并通过 `summarizer` 传入自定义函数。函数按实际使用的摘要 LLM 为摘要指令、已有摘要、整段选中的旧消息和摘要输出计算预算，再调用 LLM。LangChain 直接调用聊天模型的默认流程在摘要请求超限时可能裁掉中间内容后重试。Shikigen 的函数要求整段选中的旧消息都能进入摘要请求，输入超限、生成截断、空摘要或收到占位文案时保留原上下文。 [自定义摘要入口](https://reference.langchain.com/python/langchain/agents/middleware/summarization/SummarizationMiddleware) · [LangChain 1.5.3 超限重试](https://github.com/langchain-ai/langchain/blob/8e4aab1e6fb2017a801324e97f1ec2fd50be29d2/libs/langchain_v1/langchain/agents/middleware/summarization.py#L913-L1020)

### 工具调用落在保留窗口的起点

- **切点落在 `ToolMessage` 时使用官方规则。** LangChain 收集切点后连续工具结果的 `tool_call_id`，向前找到发起调用的 `AIMessage`，将切点退到这条消息。一次并行调用的请求和全部结果原样保留，有时会多带上一次模型调用。找不到匹配时，官方切点越过连续孤立结果，让它们进入待摘要段。项目优先使用这条规则，让最近三次调用作为保留目标。 [LangChain 安全切点源码](https://github.com/langchain-ai/langchain/blob/langchain%3D%3D1.5.3/libs/langchain_v1/langchain/agents/middleware/summarization.py) · [DeepSeek 工具消息配对规则](https://api-docs.deepseek.com/guides/tool_calls/#inserting-tool-calls-mid-conversation)
- **普通回复可以作为近期原文的首条。** 官方结果会在保留尾部前插入一条摘要 `HumanMessage`。独立传入的系统提示词仍置于请求头。需要保证最新用户请求原文留在模型视野时，由项目保护这一条消息。工具组沿用原生消息格式及供应商所需字段，包括适用情形下的 `reasoning_content`。 [LangChain 摘要中间件](https://reference.langchain.com/python/langchain/agents/middleware/summarization/SummarizationMiddleware) · [DeepSeek 思考模式](https://api-docs.deepseek.com/guides/thinking_mode/)

### 手动压缩接口与按钮

新增 `POST /api/threads/{thread_id}/compact`。点击后立即受理，处理结束后返回结果。手动入口可以在低于自动阈值时工作，使用会话当前绑定的 Agent 模型，沿用最近三次模型调用的保留目标和官方安全切点。 [会话路由](../../app/routes/thread.py)

| 结果 | 接口行为 | 聊天页反馈 |
| --- | --- | --- |
| 压缩完成 | `200`，`status: compacted`，返回新 `checkpoint_id` 及估算的 `tokens_before`、`tokens_after`。 | 显示「上下文已压缩」。 |
| 历史很短或压缩后体积未下降 | `200`，`status: unchanged`，返回对应原因。 | 显示「没有可压缩的旧消息」或「本次压缩未缩小上下文」。 |
| 会话正在运行、待审批或已有压缩 | `409`，返回具体冲突状态。会话不存在时返回 `404`。 | 显示对应状态。 |
| 摘要失败、超时或保存失败 | 沿用现有错误响应。成功响应在 checkpoint 提交之后返回。 | 显示失败原因。 |

在聊天页现有工具栏加「压缩上下文」。已保存且空闲的会话可点，点击后显示「压缩中…」，同一会话的发送和重复点击暂时禁用。请求和反馈按 `thread_id` 关联，切换会话后，结果仍归到原会话。手动压缩是会话级操作，摘要调用的用量归这次操作。聊天记录、输入草稿和滚动位置继续由现有页面状态管理。 [聊天工具栏](../../frontend/src/App.tsx) · [前端 API 客户端](../../frontend/src/backend-client.ts)

### Checkpoint、并发与验收

- **模型请求与图状态各自使用所需消息。** 用 `ModelRequest.override(messages=...)` 给模型发送官方生成的摘要和近期原文。自动压缩后，摘要、摘要覆盖边界和模型调用边界随本次成功的模型响应通过 `ExtendedModelResponse` 写入后继 checkpoint。原始消息仍保存在 `state["messages"]`，`ChatStore` 用于读取完整聊天记录。 [ModelRequest.override](https://reference.langchain.com/python/langchain/agents/middleware/types/ModelRequest/override) · [ExtendedModelResponse](https://reference.langchain.com/python/langchain/agents/middleware/types/ExtendedModelResponse)
- **旧 checkpoint 按原 ID 保留。** 官方直接替换图消息时，`RemoveMessage(id=REMOVE_ALL_MESSAGES)` 和「摘要 + 保留原文」是一批更新，作用于后继 checkpoint 的 `messages` 字段。以前的 checkpoint 仍可读取。Shikigen 首版仅在临时消息副本上应用这批更新。未来若改为直接替换图消息，待写入批次就需要保留清空标记并交给 `add_messages`，结算也需要依据摘要覆盖记录核对本次 Run 的原始消息。当前读取逻辑会在和空列表预合并时提前消耗清空标记。 [LangGraph 删除消息](https://docs.langchain.com/oss/python/langgraph/add-memory#delete-messages) · [Checkpoint 历史](https://docs.langchain.com/oss/python/langgraph/checkpointers#checkpoints) · [Checkpoint 读取](../../packages/harness/shikigen/checkpoint/reader.py) · [Run 一致性检查](../../packages/harness/shikigen/runtime/run_consistency.py)
- **手动压缩保存独立的摘要状态。** 从已结算的最新会话快照读原消息并验证结算，提交一个仅更新摘要字段的后继快照，沿用最近一次 Run 的结算标记。下一轮读取同一份快照来构建模型请求和核对原消息。子 Agent 的摘要和调用边界使用各自的执行图与 checkpoint 命名空间。 [启动与会话协调](../../packages/harness/shikigen/runtime/runs.py) · [Checkpoint 写入](../../packages/harness/shikigen/checkpoint/finalization.py)
- **同一会话的写入沿用 Runtime 协调。** 在会话锁内检查空闲并登记手动压缩。调用摘要模型期间释放锁，生成后重新取得锁，核实会话仍有效、仍空闲、源 checkpoint 仍是最新，再提交。登记期间同一会话的发送与重复压缩返回冲突。模型调用设有时限，所有退出路径都释放登记。失败或取消时保留原快照。 [Runtime 生命周期](../../packages/harness/shikigen/runtime/lifecycle.py) · [Checkpoint 写入](../../packages/harness/shikigen/checkpoint/finalization.py)
- **旧快照恢复与消息投影。** 待审批的 Run 继续沿准确的 checkpoint 恢复。取消和错误收尾以已持久化的摘要状态为准，已有原始消息可用于重建窗口。测试旧版无摘要字段的 checkpoint，确认摘要模型输出只进入模型上下文。 [流式适配器](../../packages/harness/shikigen/core/graph_events.py) · [审批恢复](../../packages/harness/shikigen/runtime/recovery.py)
- **首版验收。** 用多轮工具调用复现一次 Run 中途越过阈值并成功继续。核对模型输入以最近三次调用为目标，命中工具结果时多保留完整调用组，系统提示词、本次新增消息和每条工具结果各出现一次。覆盖切点落在并行工具组中间、孤立工具结果、普通模型回复、摘要不足以缩小上下文、重复压缩，以及子 Agent 使用较小窗口先触发。用 SQLite 验证压缩后审批恢复与取消、手动压缩后立即开启下一轮，确认工具执行次数和原始聊天历史正确。
