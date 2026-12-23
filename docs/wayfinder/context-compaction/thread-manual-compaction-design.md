# 第五票 · 通过 /compact 手动压缩上下文

**系统设计 · 2026-12-22 · 基线 `3da6286`**

[首版 PRD](../../../.scratch/context-compaction/PRD.md) · [第五票](../../../.scratch/context-compaction/issues/05-thread-manual-compaction.md) · [开发方案](plan.md) · [命令入口调研](../../research/compact-command-routing.md) · [摘要指引调研](../../research/compact-command-guidance.md)

## 一、用户发送命令后会发生什么

**每次被接收的手动压缩都创建自己的 Run。** 用户在空闲会话输入 `/compact [instructions]` 并发送，或者点击「压缩上下文」由前端代发 `/compact`。正式聊天和智能体编辑器中的测试会话都通过各自的普通发送接口提交命令。主图在调用对话模型之前处理命令，生成摘要后结束本次执行。会话保持可用，等待用户下一次发送。

假设 Run 7 已经完成，用户希望在开始下一项任务前压缩上下文。

| 时点 | 业务历史与运行详情 | 根 checkpoint 供后续模型使用的消息 |
| --- | --- | --- |
| Run 7 结束 | 一条用户请求、16 组工具请求及结果、最终回复，共 34 条消息 | 保留这 34 条消息 |
| Run 8 收到 `/compact 重点保留审批恢复的设计依据` | 保存命令原文，建立独立的运行记录 | 沿用原有消息，命令不进入图状态 |
| Run 8 正常压缩并结算 | 命令、压缩事件、用量及终态归 Run 8，Run 7 保持原样 | 摘要、原用户请求、工具组 7～16、最终回复，共 23 条。结算标记为 Run 8 |
| Run 9 发送「继续实现审批恢复」 | 正常新增用户消息 | 在上述 23 条之后追加新请求。模型不会收到上一条命令 |

示例中每组包含一条工具请求和一条结果。最近 20 条从第 7 组的结果开始，切点要前移以保留完整的第 7 组。命令不占用这 20 条的名额。业务历史保留全部原文，摘要正文只用于模型上下文。

## 二、执行路径

```mermaid
flowchart TD
    A["手输 /compact 和可选指引"] --> R{"前端确认本会话已手动压缩且没有新对话？"}
    B["按钮代发 /compact，保留草稿"] --> R
    R -->|是| S["提示已压缩，不发送请求"]
    R -->|否| C["普通发送接口 /stream"]
    T["普通对话消息"] --> C
    C --> D["start_run 创建 Run 并保存用户消息"]
    D --> E["Agent Loop 解析入口，将命令放入运行上下文"]
    E --> F{"abefore_agent 读到 compact 命令？"}
    F -->|否| G["abefore_model 判断自动压缩"]
    G --> H["调用对话模型"]
    H -->|请求工具| I["审批及工具执行"]
    I --> G
    H -->|回答完成| Z["图退出并执行 Run 收尾"]
    F -->|是| J["直接检查已保存的历史"]
    J -->|空历史或无安全切点| K["保留原上下文"]
    J -->|可压缩| L["调用摘要模型，检查结果"]
    L -->|有效且缩小输入| M["返回摘要和保留原文"]
    L -->|未缩小| K
    K --> N["jump_to = end"]
    M --> N
    N --> Z
    L -->|生成失败| P["记录失败并传播异常"]
    P --> Z
    Z --> Q["finish_checkpoint、结算、校验及 SSE 收尾"]
```

[聊天接口](../../../app/routes/run.py#L111) 调用 [RunService.start_run()](../../../packages/harness/shikigen/runtime/runs.py#L105)。[创建事务](../../../packages/harness/shikigen/runtime/run_transitions.py#L76) 同时写入 Run、`run_running` 和 `human_message`。界面通过 SSE 确认发送已被接收。随后 [Agent Loop](../../../packages/harness/shikigen/core/loop.py#L101) 根据本次输入构造 Graph 请求。普通消息按原样追加，手动命令通过 `AgentRunContext.command` 传递，Graph 收到 `{"messages": []}`，沿用 checkpoint 中的历史。审批恢复直接使用 LangGraph 的 `Command`，不解析聊天指令。

本票复用现有 Run 协调、事件写入、用量统计、取消和恢复流程。沿用 `run_events` 的非空 `run_id` 及原有外键，不新增表、数据库迁移、Run 类型、会话事件、专用 HTTP 路由或压缩占用集合。

## 三、中间件的职责

### 3.1 装配和作用范围

[主图工厂](../../../packages/harness/shikigen/core/agent.py#L147) 始终装配 [ContextCompactionMiddleware](../../../packages/harness/shikigen/middleware/summarization_middleware.py#L37)。正式聊天和智能体测试共用主图。两者都能手动压缩，无需为测试会话单独设置开关。

| 执行图 | 手动命令 | 自动压缩 |
| --- | --- | --- |
| 主图，开启自动压缩且容量已知 | 支持 | 每次对话模型调用前检查 |
| 主图，关闭自动压缩或容量未知 | 支持 | 跳过自动生成，已有摘要继续使用 |
| 固定子智能体 | 委派描述直接作为任务消息传入子图，不经过聊天入口解析 | 继承自动开关，按子模型的容量独立判断 |
| 静态预览 | 不发送命令 | 不运行模型 |

手动命令不受自动开关影响。关闭自动压缩后，普通对话保持原先关闭时的行为，不因中间件常驻而额外执行自动压缩或新增容量拦截。容量未知时不能计算 80% 阈值，也不能把手动保护值当作模型容量。

### 3.2 为什么选择 abefore_agent

| 入口 | 职责 |
| --- | --- |
| `abefore_agent()` | 识别到 `compact` 后直接调用 `_compact(is_manual=True)`，无需达到自动阈值。无参数时也按手动命令处理，结束后跳转到 `end` |
| `abefore_model()` | 每次对话模型调用前检查自动开关和输入预算。估算输入达到阈值时才调用 `_compact(is_manual=False)` |
| 共享的 `_compact()` | 复用入口传入的压缩前估算量，负责消息切分、摘要生成、校验和事件记录。`is_manual` 决定跳过或失败时的处理方式，`instructions` 只提供摘要指引 |
| `awrap_model_call()` | 沿用原有普通对话请求的容量检查。手动分支不会经过它 |

[LangChain 提前结束机制](https://docs.langchain.com/oss/python/langchain/middleware/custom#early-exit)允许类中间件在异步钩子上用 `@hook_config(can_jump_to=["end"])` 声明跳转目标。只有返回值包含 `jump_to: "end"` 才会跳转。图先应用消息更新，再进入 `after_agent` 收尾节点或结束节点。这样可以在同一次更新里替换消息并结束执行，无需生成占位 AI 回复。

`abefore_model()` 也能提前结束，但每组工具结果回来都会再次进入该钩子。手动命令只需在本次输入开始时识别一次。审批恢复沿用原有中断坐标，禁止在历史记录中向前搜索命令或对工具结果、摘要执行命令。

### 3.3 命令和附加指引

只解析本次新提交的普通用户入口。去掉首尾空白后，命令必须是完整的 `/compact`，后续指引与命令之间用空白分隔。[命令解析器](../../../packages/harness/shikigen/contracts/messages.py)由执行入口和一致性校验共用。无参数时 `args` 为空字符串，普通消息的 `command` 为 `None`。

| 用户输入 | 处理方式 |
| --- | --- |
| `/compact` | 跳过自动阈值，用官方默认提示词生成摘要 |
| `/compact 重点保留审批恢复的设计依据` | 只对本次摘要补充用户指定的重点 |
| `/compact 然后运行测试` | 仅作为摘要指引，不调用工具、不继续执行任务 |
| `/compactly`、`解释一下 /compact` | 正常对话 |

附加指引只影响摘要取舍。先按原规则选出可压缩内容，再把指引作为独立文本加入本次摘要请求，不替换官方主提示词。指引中的花括号等字符按普通文本处理，避免被当成模板占位符。配置和回调仅在本次请求内生效，不修改共享模型、中间件或后续自动压缩的提示词。

## 四、手动压缩如何处理消息

### 4.1 直接切分已有上下文

1. 从本次执行上下文取得指引。直接使用 `state["messages"]` 中的全部历史，原有摘要仍可参与本次总结。
2. 使用历史视图估算压缩前的完整对话输入，包括系统指令、工具定义和消息。复用 [现有切分方法](../../../packages/harness/shikigen/middleware/summarization_middleware.py#L104)。最后一条真实用户请求仍是最近一轮的入口，不能让命令取代它。
3. 沿用 `keep=("messages", 20)`、完整工具组、原始消息 ID、工具参数和必要的推理内容。使用当前主模型的未绑定工具版本、官方生成器、`trim_tokens_to_summarize=None` 和 120 秒总时限。内部重试共用一次压缩记录。
4. 比较采用候选前后的完整对话输入。摘要有效且输入确实缩小时，返回 `RemoveMessage(REMOVE_ALL_MESSAGES)`、带官方标记的摘要和保留原文，摘要 ID 沿用 `compaction_id`。未采用时保留原上下文，不返回消息更新。
5. 两种正常结果都在同一个钩子返回 `jump_to: "end"`。禁止通过返回空值继续调用对话模型。

### 4.2 容量与失败

手动入口跳过 80% 自动阈值。检查的是实际摘要请求，包含格式化后的历史、官方提示词和本次指引。容量未知时建议先采用 **32,768 个估算 token** 作为单次摘要输入保护值，后续按中文和长工具结果校准。该数字不代表供应商的真实窗口。超过保护值时明确报告原因，不自行截断用户原文。已知容量沿用官方生成与重试策略。

摘要超时、模型异常、空白或截断时，记录失败并向上层传播明确的执行错误，使手动 Run 按错误收尾。自动压缩仍沿用原来的回退逻辑。手动取消按现有取消流程传播，不能把取消转成普通回答或压缩成功。

### 4.3 前端拦截重复压缩

**只有前端判断是否重复压缩。** 手输命令和点击按钮共用发送前检查。当前会话最近一次 Run 的入口是 `/compact` 或带指引的 `/compact`，且按第 5.2 节确认压缩成功时，前端提示「当前上下文已压缩」，保留输入框内容，不发送请求。因此不会新增 Run、聊天消息或运行事件。仅更换摘要指引仍视为重复压缩。

前端根据当前会话已有的 Run 和事件判断，切换会话、刷新或重启后也按同一规则检查。新的普通消息被接收后，上一条手动压缩记录不再阻止提交。普通对话中的自动压缩不触发拦截。上次手动压缩未采用、失败或取消时允许重试。

后端不检查上次是否压缩成功，也不在 checkpoint 中保存去重标志。直接调用接口连续提交命令时，只要会话空闲且请求被接收，每次都创建独立 Run，按第 4.1 节重新判断当前历史能否压缩。有可压缩内容就正常生成摘要，无安全切点则按原规则结束。运行中或等待审批时仍按现有会话互斥规则处理。

## 五、Run 事件、用量和成功判定

### 5.1 正常成功的事件顺序

| 顺序 | Run 8 的事件 | 说明 |
| --- | --- | --- |
| 1 | `run_running` | 取得会话执行权 |
| 2 | `human_message` | 保存用户提交的命令，包括附加指引 |
| 3 | `compaction_started` | 即将请求摘要模型 |
| 4 | `compaction_completed` | 摘要生成成功且预计输入变小，中间件即将返回图更新 |
| 5 | `run_completed` | 执行正常结束，走原有结算流程 |

主图通过 [AgentRunContext](../../../packages/harness/shikigen/core/context.py) 的 `append_event` 使用当前 Run 的事件回调。[CompactionRecorder](../../../packages/harness/shikigen/middleware/compaction.py) 继续按 `compaction_id` 关联开始和结果。自动或手动可由本次 Run 的用户入口识别，事件中无需增加触发方式字段。摘要正文不进入聊天、运行事件或 SSE。手动命令本身及指引是用户消息，历史可见。

[TokenTracker](../../../packages/harness/shikigen/callback_handler/token_tracker.py) 沿用本次执行的回调链，每次模型实际报告的用量只计入本次 Run 一次。压缩前后估算量表达上下文大小，不能用它们的差额代替模型用量。

### 5.2 不同结果如何收尾

| 情况 | 压缩事件 | Run 与页面反馈 |
| --- | --- | --- |
| 摘要有效且缩小输入 | 开始、完成 | 正常收尾后展示前后估算量 |
| 有历史但无安全切点 | 单条 `compaction_unchanged`，原因是无可压缩内容 | 正常结束，模型调用为 0 |
| 空会话没有历史 | 不伪造正数估算量，跳过压缩事件 | 已接收的命令正常结束，提示暂无历史，模型调用为 0 |
| 已生成但未缩小 | 开始、未采用 | 正常结束，保留原上下文，展示未采用原因 |
| 保护预算不足 | 在模型调用前停止 | Run 报错并提示配置容量，模型调用为 0 |
| 生成超时、空白、截断或模型异常 | 开始、失败 | Run 报错，可重新发送命令 |
| 用户取消 | 已开始时尽力记录取消原因 | 沿用 Run 的取消终态和恢复规则 |
| 已记录完成后快照写入失败 | 保留原生成事件 | 显示运行或一致性错误，不能宣告已保存 |

本稿建议对手动跳过的情况单独写未变化事件，前后估算量相等，使用现有 `reason` 说明原因，无需虚构摘要调用。现有 [CompactionEstimate](../../../packages/harness/shikigen/contracts/events.py#L93) 要求估算量为正，空历史走表中的独立分支。自动压缩只检查阈值或无切点时仍不写事件。

**成功需要区分摘要生成和执行收尾。** 收到 `compaction_completed` 时可以显示「摘要已生成，正在保存」。只有 Run 正常结束、事件流正常收尾且未出现一致性错误，才显示压缩成功。数据库中的终态可能早于收尾校验提交。若出现 `run_checkpoint_inconsistent` 等错误，即使已读到完成事件也应显示异常。断线后只重放已保存的运行事件，结果未知时不自动重发。

**回放的限制。** [RunObservation](../../../packages/harness/shikigen/runtime/run_observation.py) 不读取 checkpoint。若业务库已记录 Run 完成，但最终快照保存失败，刷新后可能显示「已压缩」。[下次发送](../../../packages/harness/shikigen/runtime/runs.py)仍会检查上一轮的一致性，发现不一致时返回 HTTP 409。

## 六、checkpoint 与业务消息如何核对

### 6.1 核对命令与摘要的归属

[一致性校验](../../../packages/harness/shikigen/runtime/run_consistency.py) 需要区分普通用户消息和手动命令。普通消息应出现在图中，手动命令只保存在业务历史中。

- 只解析本次 Run 的第一条消息事件。若为手动压缩命令，校验它的消息 ID 未出现在根快照中。校验直接使用已加载的事件，无需额外查询业务消息。
- 核对本次 Run 的结算标记、待执行状态及业务消息。手动成功时，根快照第一条必须是官方摘要，且 ID 匹配本次 Run 的 `compaction_completed`。已有摘要不能冒充本次新摘要。跳过压缩时不要求新摘要。
- 手动 Run 只应有入口命令，没有新的正常助手回复或工具消息。上一轮的原始消息仍归上一 Run。开始 Run 8 前按既有逻辑校验 Run 7，Run 8 的收尾无需为 Run 7 补写事件。保留普通对话与长工具链现有的缺失、内容和配对校验。
- 使用 [finish_checkpoint()](../../../packages/harness/shikigen/checkpoint/finalization.py#L18) 结算，最终根快照使用本次 Run 的 `run_id` 和终态。入口快照、中间快照和最终快照都不应包含命令消息。

### 6.2 中断发生在中间件返回之前

命令和指引只随 [AgentRunContext](../../../packages/harness/shikigen/core/context.py) 传入本次执行。即使摘要调用期间取消、超时或进程退出，图中也没有命令消息或需要重置的 `command` 状态。

[执行收尾](../../../packages/harness/shikigen/runtime/run_execution.py)和[重启恢复](../../../packages/harness/shikigen/runtime/recovery.py)都沿用通用的 `finish_checkpoint()`，无需查询命令 ID、过滤消息或补写历史。

已经落盘的摘要按现有规则保留，未提交的整批消息替换仍由 [checkpoint_messages()](../../../packages/harness/shikigen/checkpoint/reader.py#L24) 跳过。快照保存失败时沿用既有错误和续发保护，不从业务历史拼装候选摘要。

### 6.3 变更边界

| 位置 | 第五票职责 |
| --- | --- |
| [主图工厂](../../../packages/harness/shikigen/core/agent.py) 与 [子图工厂](../../../packages/harness/shikigen/core/subagents.py) | 主图和子图直接创建同一类中间件，自动开关只控制自动压缩 |
| [摘要中间件](../../../packages/harness/shikigen/middleware/summarization_middleware.py) | 手动和自动两种钩子、共享摘要逻辑、指引隔离和提前结束 |
| [消息契约](../../../packages/harness/shikigen/contracts/messages.py) 与 [一致性校验](../../../packages/harness/shikigen/runtime/run_consistency.py) | 共用命令识别，收窄入口消息豁免，核对手动摘要是否生效 |
| [执行入口](../../../packages/harness/shikigen/core/loop.py) 与 [运行上下文](../../../packages/harness/shikigen/core/context.py) | 新消息进入 Graph 前解析命令，命令只随本次执行传递。审批恢复原样转交 LangGraph |
| [前端会话状态](../../../frontend/src/conversation-state.ts#L615) 与 [聊天输入框](../../../frontend/src/components/Conversation.tsx#L201) | 发送前拦截重复压缩、按钮草稿保护、命令结果和错误展示 |

## 七、前端发送和会话互斥

正式聊天沿用 `POST /api/threads/{thread_id}/stream`，请求体如下。智能体测试沿用 [草稿测试接口](../../../app/routes/agent_tests.py#L51) `POST /api/agent-tests/{test_session_id}/stream`，在请求中一并提交当前智能体草稿。两处的按钮都发送无参数命令。测试会话的历史和 checkpoint 只保存在独立内存中，结束测试后清除。

```json
{"message": "/compact"}
```

- **手输。** 沿用普通消息的发送、接受确认、错误恢复和草稿版本判断。提交后新输入的文字不得被迟到的响应清空。
- **按钮。** 直接提供固定的发送文本。发送记录与当前草稿分开，不能先把输入框改成命令再模拟回车。接受、失败、取消、重连和切换会话时，原草稿及其后续编辑都要保留。
- **可用性。** 正式聊天或智能体测试已有空闲会话时，手输命令和按钮均按第 4.3 节检查重复压缩。按钮不依赖输入框非空、自动开关或已知容量。尚未创建会话时不代建空会话。正式聊天绑定的智能体停用时拒绝新请求，已有历史仍可读。
- **互斥。** 复用 [会话锁](../../../packages/harness/shikigen/runtime/runs.py#L90) 和[每个会话一个非终态 Run 的约束](../../../packages/harness/shikigen/persistence/schema.py#L37)。会话正在运行、手动压缩或等待审批时，重复压缩和普通发送按已有忙碌规则拒绝。旧 Run 已终结但句柄仍在收尾时沿用 `drain()`。其他会话可以继续工作。
- **展示。** 历史保留命令原文，运行详情复用 [RunEvents](../../../frontend/src/components/RunEvents.tsx)。在命令旁展示压缩中、已压缩、未采用或失败等结果，不合成 AI 回复。按会话 ID 和 Run ID 关联结果，切换会话后继续使用原有观察和重放流程。

## 八、验证顺序与已有证据

### 8.1 设计阶段的内存实验

使用 LangChain 1.5.3、LangGraph 1.3.0、模型替身、InMemorySaver、内存 SQLite 和项目现有执行协调器。以下记录早期方案的实验结果。

| 实验 | 观察结果 |
| --- | --- |
| 手动摘要后跳转到结束节点 | 摘要调用一次、普通对话调用零次。没有 AI 回复也可以结束 Run |
| 将命令保留在最终快照 | 收尾通过，但下次对话模型收到旧命令 |
| 当场移除命令，保留原一致性校验 | 收尾和续发前校验均报 `RunCheckpointMismatch` |
| 下一轮再移除命令 | 实验中下一次请求不含命令，但命令会留在前一份结算快照里 |
| 改用 `abefore_agent` 处理命令 | 能生成摘要并提前结束。短历史可以零次模型调用直接结束 |

最终方案在进入 Graph 之前分离命令和对话消息，从源头避免命令进入 checkpoint。保留手动 Run 的专用一致性校验。

### 8.2 实施验收

1. 用[主图测试](../../../tests/test_compaction_graph.py)检查普通发送、手动成功、无切点、指引与自动提示词隔离。模型替身记录每次输入。手动路径对话调用和工具执行均为零。
2. 用 [HTTP、SSE 和运行事件](../../../tests/test_run_events.py)验证独立 Run、命令原文、开始和结果、用量、无助手回复以及重放。证明自动关闭和容量未知时命令依然有效，审批恢复不重复处理命令。用[执行入口测试](../../../tests/test_loop.py)验证指引、未知命令与普通消息的区分。检查 SQLite 中间快照及待写入消息均不含命令。
3. 用[长工具链案例](../../../tests/test_long_tool_compaction.py)和文件型 SQLite 验证 34 条到 23 条、原始消息可读、重启后立即续发。绕过前端，在上次压缩成功并结算后再次调用发送接口，验证新 Run 按当前消息正常切分，有安全切点时调用摘要模型，无安全切点时按原规则结束。
4. 覆盖模型异常、超时、空白、截断、未缩小、取消、执行中断后重启、快照写入失败和已记录完成但摘要未保存。验证命令不会进入后续模型请求，普通用户消息缺失仍会被拒绝。
5. 覆盖发送与压缩的双向冲突、待审批、停用、跨会话并行。验证 [输入框](../../../frontend/tests/message-composer.test.mjs)、[草稿](../../../frontend/tests/message-drafts.test.mjs)和[会话状态](../../../frontend/tests/conversation-state.test.mjs)。手动压缩成功后，点击按钮、手输相同命令或更换指引均不发请求，草稿保留。刷新和切换会话后仍按各自历史判断。新对话后可再次压缩，未采用、失败或取消后可重试。

6. 在[智能体测试接口](../../../tests/test_agent_tests_api.py)关闭自动压缩，手动指定摘要重点并继续对话。下一次模型请求应包含摘要，且不携带命令和指引。在[测试面板](../../../frontend/tests/agent-test-dom.test.mjs)验证按钮保留草稿、结果展示和重复发送拦截。

本票涉及运行收尾和 checkpoint 恢复，实施时按[项目高风险验证规则](../../../AGENTS.md)安排专项和相关集成回归。
