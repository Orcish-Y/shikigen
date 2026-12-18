# Token Estimator 设计方案

2026-12-16 · 提议稿 · 首版范围为主 Agent 自动压缩

## 要解决的问题

主 Agent 在发出下一次对话请求前，需要知道这份输入大约占多少 token。[摘要中间件](../../packages/harness/shikigen/middleware/summarization_middleware.py)现在既决定何时压缩、保留哪些消息，又处理工具定义、中文文本和 DeepSeek 推理字段的计数。接入另一种模型时，容易把供应商协议写进压缩流程。

建议在 `packages/harness/shikigen/core/token_estimator.py` 提供一个按模型和请求配置创建的 `TokenEstimator`。首版把现有算法原样迁出，验收以**同一份输入得到相同估算值、相同压缩决定和相同超限行为**为准。估算精度改进单独验证，避免把重构造成的偏差当成优化。

## 在 Harness 中的位置

| 需要回答的问题 | 负责的模块 | 结果 |
| --- | --- | --- |
| 本次最多能输入多少？ | [resolve_model_input_token_limit](../../packages/harness/shikigen/core/model.py) | 已扣除必要输出预留的上限，或未知 |
| 这份对话输入预计占多少？ | 新增 TokenEstimator | 非负整数，单位为输入 token |
| 何时压缩、是否采用摘要、能否继续调用？ | [LeadSummarizationMiddleware](../../packages/harness/shikigen/middleware/summarization_middleware.py) | 压缩决策与容量检查 |
| 哪些原生字段会发给供应商？ | 模型适配层，如 [DeepSeekChatModel](../../packages/harness/shikigen/core/deepseek_model.py) | 实际请求 |
| 已完成的调用用了多少？ | [TokenTracker](../../packages/harness/shikigen/callback_handler/token_tracker.py) | 供应商报告的用量，按运行累计 |

估算器只读取输入。它不改消息、不写 checkpoint 或事件、不发网络请求，也不从历史 `usage_metadata` 推算本次占用。预算上限只在决策时使用，避免再次扣除输出预留。

## 接口与生命周期

| 入口 | 调用约定 |
| --- | --- |
| `TokenEstimator.for_model(model, system_prompt, tools)` | 在图装配时创建，选择估算规则，预计算固定开销。允许没有系统指令或工具。 |
| `estimate_input_tokens(messages) → int` | 同步估算下一次对话请求。传入按发送顺序排列的图消息，含已有摘要、用户消息、AI 消息和工具结果。空列表只返回固定开销。 |

[主图装配](../../packages/harness/shikigen/core/agent.py)会先加入可选的 `task` 工具，再把最终工具列表和规范化后的系统指令交给中间件。保留这个顺序。在 `LeadSummarizationMiddleware.create_for_model` 确认上限已知后构造估算器，连同模型与上限传给中间件。关闭自动压缩或上限未知时沿用现有跳过路径。

调用方无需传入供应商名、`should_count_reasoning` 或阈值。系统指令和工具定义已绑定，传入消息时不要再次拼入它们。图消息中真实存在的历史系统消息仍按原顺序计数。估算器只保存固定开销和所选规则，不缓存历史消息或上次结果，多个会话可独立调用。底层估算失败时保留异常，禁止用零值放行。

这个接口依赖当前图的模型、系统指令和工具定义在装配后固定。如果以后允许中间件逐次改写这些输入，需按当次有效配置重新绑定，并保证压缩前后使用同一配置。首版不引入全局缓存或按模型名复用实例。

## 估算规则

**总估算量 = 工具定义估算量 + 系统指令估算量 + 当次消息列表估算量。**

1. 工具定义沿用 LangChain 的 `count_tokens_approximately`，用空消息列表和最终工具列表计算一次。系统指令存在时，单独包装为一条 `SystemMessage`，使用与对话消息相同的规则计算一次。
2. 通用规则对消息列表调用 `count_tokens_approximately`，保持历史用量缩放关闭。角色、工具调用、工具结果关联 ID 和内容块按当前依赖的规则处理，不再手工追加一遍。未知模型沿用此规则。
3. 当前 `model._llm_type == "chat-deepseek"` 时，在通用结果上补计两类字节。每条消息正文补 `UTF-8 字节数 − 字符数`，包括中文工具结果。仅当绑定的工具列表非空时，再累加所有历史 `AIMessage.additional_kwargs["reasoning_content"]` 的完整 UTF-8 字节数。缺失或非字符串跳过，单条消息没有 `tool_calls` 也要检查。
4. 在**一次消息列表估算内**合并上述两类差额，除以 4 后向上取整一次。系统指令与对话列表分别取整，保持现有数值。该修正是本项目的近似算法，不能保证估算值一定高于真实用量。

例如，某条工具结果为「中」，正文差额为 2 字节。另一条 AI 消息带有 `"ab"` 的推理文本，再补 2 字节。携带工具时，这一批消息在通用结果上增加 1 token。若分别取整会增加 2 token，足以改变恰好位于阈值的判断。

### 供应商差异如何收口

首版用一个具体类和内部计数函数承载通用、DeepSeek 两条路径。保留现有模型识别方式，避免为判断模型类型提前导入 DeepSeek SDK。序列化仍由适配层负责，估算器不调用 SDK 私有序列化方法。用同组消息分别验证发出的请求和估算增量，防止两处规则漂移。

[DeepSeek 思考模式文档](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/#工具调用)规定了携带工具时的历史回传要求。其他模型接入专项规则前，逐项确认适配层实际发送了什么、供应商会保留什么、通用计数器已覆盖什么。签名或加密字段的字节长度不能直接换算成模型使用的推理 token。出现第二套独立修正规则后，再考虑拆分内部策略，调用方接口保持不变。

## 压缩流程如何使用

| 时机 | 传入消息 | 中间件决策 |
| --- | --- | --- |
| `abefore_model` 开始时 | 当前图消息 | 达到有效输入上限的 80%（向上取整）且有安全切点时尝试压缩 |
| 候选摘要生成后 | 包装好的候选摘要及保留消息 | 仅当新估算值严格更小时采用，事件沿用前后两个整数 |
| `awrap_model_call` 调用模型前 | 当次 `request.messages` | 大于上限则阻止发送，等于上限仍可发送 |

例如上限为 10,000，估算 8,000 时可以尝试压缩。候选仍为 8,000 则丢弃。若原输入为 10,500，压缩后降至 10,100，摘要符合缩小条件，最终容量检查仍会拦截请求。两项判断各自保留。

这里比较的是压缩前后**下一次对话请求**的大小。生成摘要本身使用不同的提示词和未绑定工具的模型，不能套用对话估算器的固定开销。摘要调用的实际用量继续走现有回调。

## 实施顺序与验收

1. **固定现有行为。** 先在 [主图测试](../../tests/test_compaction_graph.py) 和 [请求测试](../../tests/test_chat_model.py) 补齐缺口，特别是历史 AI 消息没有调用工具但请求带工具的情形。记录代表性输入的旧估算值，作为迁移对照。
2. **提取并接入。** 新增估算器，将固定开销、模型选择和字节修正整体迁入。用同一个实例替换三处估算，移除中间件中的重复逻辑。保留原有阈值、消息切分、摘要生成、事件及超限错误。无需改动图状态或存储格式。
3. **从公开入口验证。** 新增 `tests/test_token_estimator.py`，按下表验证。断言使用固定样本、独立的基线或明确的增量，避免用新估算器为自己生成期望值。

| 场景 | 验收条件 |
| --- | --- |
| 固定开销 | 空输入、无提示词、带提示词和含 `task` 工具时均只计一次。重复估算不重复生成工具 schema |
| 通用模型 | 混合文本、工具调用和历史摘要与原基线一致。修改历史用量不改变结果 |
| DeepSeek | 有工具和无工具分别验证。长中文结果均有修正，推理补计只在有工具时生效。覆盖无调用的历史 AI 消息、空值、非字符串和合并取整 |
| 原生请求 | 用模拟 HTTP 捕获项目适配器发出的工具请求，核对历史推理字段与估算增量。仅切换工具列表时，比较增量需扣除工具定义本身的开销 |
| 隔离与错误 | 两个配置交替估算不串值，消息不变。底层计数异常可见，不能继续发送超限请求 |
| 图行为 | 覆盖阈值前一格、恰达阈值、无安全切点、摘要等大、缩小后仍超限、恰等于上限、容量未知和开关关闭 |

实现阶段按中风险做模块专项验证，重点是估算偏差可能改变压缩时机或放行超限请求。在仓库根目录分别运行 `uv run python -m unittest discover -s tests -p "test_token_estimator.py"`、`uv run python -m unittest discover -s tests -p "test_chat_model.py"` 和 `uv run python -m unittest discover -s tests -p "test_compaction*.py"`。这些是计划执行的检查。

## 后续复用

[子智能体自动压缩](../context-compaction/issues/04-subagent-auto-compaction.md)按子图自己的模型、指令和工具创建实例。[手动压缩](../context-compaction/issues/05-thread-manual-compaction.md)可在容量未知时独立估算，由手动入口决定预算。这两条路径留给各自的任务。若要校准估算精度，单独对照同一次对话请求的估算值与供应商返回的输入用量，按模型和样本类型分析低估幅度。
