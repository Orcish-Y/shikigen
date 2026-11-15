# Agent 的 history、event 与 checkpoint 一致性调查

调查日期：2026-11-13。覆盖 deer-flow、DeepSeek Harness、OpenClaw、Hermes 的固定版本官方源码，以及 LangGraph 当前官方文档。

目的：核实主流项目是否维护两份独立的执行事实，并追求 history/event 与执行 checkpoint 完全一致；或者采用单一事实来源、派生视图、请求前修补、恢复时对账。本文不替本项目决定是否放弃原子提交，也不修改实现。

## 阅读口径与证据范围

- **源码事实**：在下列固定 SHA 的官方仓库源码直接看到的行为。
- **推断**：由具体写入、读取顺序推导的故障性质，明确标注。
- **未验证**：没有运行项目或测试，或未覆盖的入口。不能把本次未找到某机制写成整个项目没有该机制。
- **术语**：LangGraph checkpoint 指保存图状态、任务与继续执行位置的执行检查点。日志 `flush`、模型上下文压缩载体、文件回滚快照和投影缓存即使名字包含 checkpoint，也不能直接等同于它。
- 本次只读调查源码与官方测试，未安装依赖、启动项目、运行测试或改动 Git。源码临时缓存在系统临时目录及 `.scratch/agent-history-consistency/`；引用使用固定 SHA 的官方永久链接。本机约定的 deer-flow 路径不可用，因此改查官方仓库，不将远端版本等同于旧学习样本。

| 项目 | 固定调查版本 | 已追踪的主要链路 |
| --- | --- | --- |
| DeepSeek Harness | [`39163dd30f703a79079e2d2446545cff3c453738`](https://github.com/deepseek-ai/deepseek-harness/tree/39163dd30f703a79079e2d2446545cff3c453738) | Session log → deriveMessages；语义 flush；JSONL append；取消与恢复 closers；projection cache |
| Hermes | [`b9beb35060917d1b436b2cd3479e0f49b7639f0e`](https://github.com/NousResearch/hermes-agent/tree/b9beb35060917d1b436b2cd3479e0f49b7639f0e) | SQLite transcript batch → live markers；工具结果 flush → UI callback；gateway replay canonicalization；文件回滚快照 |
| deer-flow | [`1ba2755899518de2ee6674e2cfcec97922b68d1a`](https://github.com/bytedance/deer-flow/tree/1ba2755899518de2ee6674e2cfcec97922b68d1a) | RunJournal → event store；部分回答封存；模型请求修补；interrupt / rollback；证据封存 |
| OpenClaw | [`a7d05c7af04aa17ac57c994da238d0c60f058ca6`](https://github.com/openclaw/openclaw/tree/a7d05c7af04aa17ac57c994da238d0c60f058ca6) | SQLite raw transcript → active projection；请求前工具配对修复；不可用投影恢复 |

## 综合结论

这些样本没有呈现“history/event 与 checkpoint 必须全量相等”的统一要求。更明确的共同做法是区分原始事实、模型请求视图与执行恢复状态，再为每种故障指定权威来源、写入顺序和恢复方式。不同项目的取消语义、checkpoint 含义也不相同，不能把名字相同当作实现等价。

| 项目 | 处理不一致的主要方式 | 不能据此推导的保证 |
| --- | --- | --- |
| DeepSeek Harness | 事件日志派生 history；日志先 durable，投影 cache 后写；恢复开放尾部 | cache 不是独立图执行 checkpoint，不证明可任意拆开业务与图状态 |
| Hermes | canonical SQLite transcript；事务内 repair，结果持久化后发 UI；恢复时生成模型视图 | 工作目录文件 checkpoint 不是 Loop 恢复快照 |
| deer-flow | 部分回答可只进事件；按消息身份补齐遗漏工具结果；模型请求前修补；记录证据不完整 | 存储同库不等于一个事务；Run 结束不证明全部 trace 已持久化 |
| OpenClaw | raw transcript 是来源，投影可重建；provider replay 修补不等同重写原历史 | 没有依据把 transcript 投影当作与 LangGraph 同型的执行 checkpoint |

各行的固定版本源码和限制见后文。本文的项目建议属于从这些证据作出的设计判断，不是上游项目对本项目的要求。

## DeepSeek Harness：日志是事实来源，history 与投影是派生物

### 事实来源和所谓 checkpoint

**源码事实**：`Session.deriveMessages()` 从事件日志的 `surfaceOp` 所定义的有序 surface 推导模型消息；turn 边界等非消息事件不会进入模型请求，compaction replacement 会让被遮蔽的消息退出活动 surface。它有缓存，但不是另一份独立持久化的模型 history。因此，原始 event 集合与模型看到的消息序列本来就不要求一一相同。[Session.deriveMessages，index.ts:1062](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/core/session/src/index.ts#L1062)

`session-checkpoint-policy` 的 checkpoint 是**同一事件日志的持久化屏障**。`afterCheckpoint()` 先 `await ctx.sessions.flush(session)` 再构造下游模型流；`tools/execute` 在顶层工具体前 flush，flush 后再次检查 abort；`agent/pre-step` 在下一步前 flush 上一步事件。它没有保存独立图任务游标，也不是第二个执行状态存储。[afterCheckpoint / apply，index.ts:34、63](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/session/session-checkpoint-policy/src/index.ts#L34)

**推断**：在这条主链路中，消除“双份事实”问题的主要方式是让消息历史从 durable log 重建，而不是在 history 与独立图 checkpoint 之间做跨存储提交。这不证明整个插件生态没有其他持久化状态。

### 写入时机与保证边界

`SessionHandle.append()` 的公共契约是接受连续事件批次，首个 seq 必须接续已存日志；通用后端可以缓冲，只有成功 `flush()` 承诺 crash durability。当前 JSONL `append` 实现的保证更强：事件批次完成即已持久化；`flushStorage()` 对已 materialize 的 session 可以直接返回，注释明确 appends 已 durable。不要把通用服务契约和当前后端实现混为一谈。[SessionHandle.append / flush，handle.ts:84](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/session/session-persistence/src/handle.ts#L84)、[JSONL append / flushStorage，storage.ts:184](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/session/session-persistence-jsonl/src/storage.ts#L184)

JSONL 的 append 顺序还包括：先处理 torn-tail 截断，再把从尾部恢复出的完整事件 durable rewrite，随后持久化新批次，最后推进状态。这保护的是可解释的连续日志前缀；它不能把外部工具副作用与本地日志变成同一事务。[JsonlSessionHandle 的 durable append body，storage.ts:319](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/session/session-persistence-jsonl/src/storage.ts#L319)

**源码事实**：工具与模型派发屏障失败时，不调用后续 adapter / 顶层工具体，属于 fail-closed。独立插件未加载时不能外推同等保证；嵌套工具调用复用外层 durable call，不在此处分别做顶层屏障。[checkpoint policy.apply，index.ts:52](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/session/session-checkpoint-policy/src/index.ts#L52)

### 取消、崩溃与工具结果配对

**源码事实**：运行中的 step 捕获失败后，用 `ToolCallRecovery.results()` 追加缺失的 `tool/result`；`finally` 追加 `step/end`，外层 `finally` 追加 `turn/end`。所以正常取消/失败有主动结算路径，而非只在下一次模型请求时临时抹掉尾巴。[AgentLoop step catch/finally，agent.ts:367](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/core/agent-loop/src/agent.ts#L367)、[turn finally，agent.ts:424](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/core/agent-loop/src/agent.ts#L424)

硬崩溃恢复由 `resumeWith()` 完成：先拿 write handle 排除同进程竞争恢复，再读 physically valid log，计算 `interruptedTurnClosers()`，将 synthetic closers 通过**同一个 handle**作为普通批次 append，然后用原日志加 closers 构造 session。closers 包括缺失结果、尚未关闭的 step 和 `turn/end { interrupted }`。[resumeWith，index.ts:788](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/core/agent-loop/src/index.ts#L788)

`ToolCallRecovery` 区分两个不同事实：

- assistant 已提出调用，但没有 recorded `tool/call`：`TOOL_NOT_STARTED`。
- 已有 recorded `tool/call`，没有 durable result：`TOOL_OUTCOME_UNKNOWN`。

后一种不会伪造“执行失败/没有发生”。恢复文本明确指导只读或幂等操作可以考虑重试；可能有副作用时先核实外部状态或询问用户，不能盲重试。修复只处理开放尾部，已关闭 step 的历史缺失不会在此处被任意重写。[ToolCallRecovery.observe / results，repair.ts:103](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/core/session/src/repair.ts#L103)、[openTurnClosers，repair.ts:47](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/core/session/src/repair.ts#L47)

官方 hard-crash 测试在工具副作用标记出现后 `SIGKILL` 子进程，并断言 durable call 恢复为 `ToolOutcomeUnknownError`，模型提示包含 “Do not retry blindly.”。**本次仅阅读测试，未执行；该套件源码明确在 Windows skip**。[crash-recovery.e2e.ts:92](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/session/session-checkpoint-policy/tests/crash-recovery.e2e.ts#L92)

### 确实存在第二存储：可落后的 projection cache

`session-projection-cache` 是值得区分的实例：它持久化投影单元状态和 seq，但源码明确称其为 fold shortcut，不能作为 authority。版本/身份不符可以丢弃重建，写入失败保持 stale；冷读从缓存水位继续 replay 日志尾部。[projection-cache 模块契约，index.ts:1](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/session/session-projection-cache/src/index.ts#L1)、[coldSnapshot，index.ts:275](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/session/session-projection-cache/src/index.ts#L275)

`write(session)` 先取投影 cut，再对仍在 live store 的 session 执行 `await sessions.flush(session)`，最后写 cache。注释说明要允许 cache 落后日志，避免 cache 超前 durable log 形成 phantom values。detach 场景依赖 persistence retirement drain，冷读 anchored floor 还会检查越界。因此应精确表述为**有顺序屏障、seq/身份校验和重建机制**，不能把它描述为任意独立双写。[write，index.ts:247](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/session/session-projection-cache/src/index.ts#L247)

**已确认范围内的结论**：这个跨日志与 cache 的路径没有使用两种存储的原子 commit，而是日志先 durable，派生 cache 后写，容忍 cache 落后并重建。这里的 cache checkpoint 仍不是 LangGraph 执行 checkpoint；不能据此直接证明本项目的 `runs` / `run_events` / Graph checkpoint 可以任意分离。

## Hermes：SQLite transcript 持久化，UI 事件后发，恢复 history 有明确转换

### 事实来源和 checkpoint 分类

`hermes_state.py` 将 `SessionDB` 定义为 SQLite session metadata、message history、model config 与 FTS 状态存储。`agent/session_persistence.py` 把 AIAgent 的 durable transcript 写入它；`gateway._build_gateway_agent_history()` 再把 stored transcript 转为 agent replay messages。因此在已追踪链路里，持久化消息是恢复输入，UI progress callback 不是反向重建执行状态的事实来源。[hermes_state.py:1](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/hermes_state.py#L1)、[SessionPersistenceMixin，session_persistence.py:509](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/session_persistence.py#L509)、[_build_gateway_agent_history，run.py:1243](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/gateway/run.py#L1243)

本次未在上述会话执行链路确认另有 LangGraph 式独立图执行 checkpoint。已确认的 `tools/checkpoint_manager.py` 是 working-directory 文件快照，使用共享 shadow Git store，在文件修改前保存，供 rollback；它不是执行 Loop 状态 checkpoint。上下文压缩或 provider reasoning 载体里的 checkpoint 字样也不能据名字提升为通用执行检查点。[checkpoint_manager.py:1](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/tools/checkpoint_manager.py#L1)

### 写入时机、事务及一致性检测

`_db_flush_collect()` 收集未持久化的消息；`_db_flush_write()` 调用 `append_messages_batch()`，成功后才 `sync_flushed_message_markers()`。持久化标记刻在具体消息 dict 上，而非易漂移的位置下标或可复用的 `id(msg)`。`_persist_session()` 覆盖各 exit path；`_flush_messages_to_session_db()` 用 agent 级锁串行化 direct flush 与 turn-boundary flush。[collect / write，session_persistence.py:308](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/session_persistence.py#L308)、[flush，session_persistence.py:543](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/session_persistence.py#L543)

`SessionDB.append_messages_batch()` 默认把一批消息放进一个写事务；`_append_messages_in_transaction()` 在同事务内做写权限/lease guards、transcript repair、插入以及 session counters 更新。可选的 `chunk_rows` 用于大批复制时会分多次事务，不能把它描述为整个大复制无条件原子。[append_messages_batch，hermes_state_messages.py:431](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/hermes_state_messages.py#L431)

底层 `_execute_write()` 显式 `BEGIN IMMEDIATE`，由统一函数负责 commit。`_execute_transcript_write()` 在失败/重试前恢复 `_row_id`、digest、timestamp，避免已回滚的 row id 被复用后错误认领其他消息。[SessionDB._execute_write，hermes_state.py:1014](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/hermes_state.py#L1014)、[_execute_transcript_write，hermes_state_messages.py:474](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/hermes_state_messages.py#L474)

这不是“只在结束后比较两份总量”：`resolve_and_repair_transcript_batch()` 在写事务内用 durable row、message UID 与 row snapshot 检测 live/durable 差异、去重、处理原地 sanitizer 改写和并发 winner adoption；commit 后再把 canonical durable 字段同步回 live dict。[resolve_and_repair_transcript_batch，transcript_repair.py:187](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/transcript_repair.py#L187)、[sync_flushed_message_markers，transcript_repair.py:412](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/transcript_repair.py#L412)

### 工具结果先入 durable transcript，再投影 UI

`_flush_session_db_after_tool_progress()` 明确解释增量持久化原因：工具副作用可能自行杀死/重启进程，不能等 turn-end。工具结果处理会先构造并 append tool message，成功 flush SQLite 后才调用 `tool_progress_callback("tool.completed", ...)`；flush 失败返回 `None`，让调用者停止该批次。[tool progress flush，tool_executor.py:202](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/tool_executor.py#L202)、[结果 append → flush → callback，tool_executor.py:1179](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/tool_executor.py#L1179)

**推断**：在结果 durable 之后、UI callback 之前崩溃，UI 可以少看到一次 live completion，但恢复仍可从 canonical transcript 获取实际结果。这说明其 UI 事件和模型恢复消息无需时时完全同步；保证来自持久化先后关系。

本次没有继续扩检 assistant tool-call 生成到首次工具 dispatch 的完整 caller 链；持久化模块注释说明 assistant/tool rows 在工具执行前已保存，但不能仅凭该注释断言所有兼容入口均有统一 fail-closed 机制。[持久化尾部保留说明，session_persistence.py:530](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/session_persistence.py#L530)

### 取消和硬崩溃：保留副作用未知，不把它伪装为未执行

正常中断时，`turn_finalizer._close_transcript_tail()` 调用 `close_interrupted_tool_sequence()` 关闭消息序列；最终走 session persistence。工具 executor 也有 KeyboardInterrupt 与 worker interruption 的 synthetic result 路径。**不能把正常取消结果文本等同于外部副作用没有发生**。[turn_finalizer.py:240](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/turn_finalizer.py#L240)、[tool worker interruption，tool_executor.py:969](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/tool_executor.py#L969)

恢复时，gateway 对 stored transcript 调用 `canonicalize_replay_history()`；函数承诺不修改输入，统一执行中断块、dangling tail、过期危险确认的清理，让各 resume surface 与 send path 使用相同转换规则。[gateway replay，run.py:1310](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/gateway/run.py#L1310)、[canonicalize_replay_history，replay_cleanup.py:155](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/replay_cleanup.py#L155)

具体策略不是一律补“cancelled”：

- 已中断的只读 assistant→tool block 可以从 replay history 删除。
- 含副作用调用的中断 block 保留，受影响 result 改写为 orphan recovery，带 `effect_disposition="unknown"`，提示先核实状态再重试。
- 尾部只有 assistant tool_calls、完全没有结果时，若含副作用调用，追加 synthetic unknown results；否则删除只读 dangling tail。
- `strip_dangling_tool_call_tail()` 明确只处理零结果尾巴，部分已有结果的情况不由该函数解决；不能据此声称它覆盖所有不合法序列。

以上由 `strip_interrupted_tool_tails()`、`strip_dangling_tool_call_tail()` 和 `_orphan_recovery()` 直接实现。注释给出故障动机：`docker restart` 本身杀掉 gateway，结果未保存；如果抹掉副作用证据或让模型无依据重新执行，会形成无限重启。[replay_cleanup.py:75](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/replay_cleanup.py#L75)、[dangling recovery，replay_cleanup.py:121](https://github.com/NousResearch/hermes-agent/blob/b9beb35060917d1b436b2cd3479e0f49b7639f0e/agent/replay_cleanup.py#L121)

**已确认范围内的结论**：Hermes 以 canonical SQLite transcript 支撑恢复，同时允许 replay history 是过滤/修补后的模型视图、UI 是后发投影。已看到同 SQLite 事务中的 repair 和 guards；没有在已追踪链路确认另一个执行 checkpoint 与 SQLite transcript 的跨存储原子 commit。没有证据支持把它概括为“各自任意写，结束后随便校验”。

## deer-flow：事件与 checkpoint 可以有意不同，分别处理遗漏与恢复

### 部分回答与工具结果不是同一种差异

`RunJournal.record_interrupted_ai_responses()` 在流关闭且 Run 已判定 interrupted 后，封存未到 `on_llm_end` 的可见正文；用消息身份避免重复。函数明确这些事件不进入 checkpoint。因此这类差异是产品设计，不能作为两份消息必须相等的反例错误来回滚。[journal.py:956](https://github.com/bytedance/deer-flow/blob/1ba2755899518de2ee6674e2cfcec97922b68d1a/backend/packages/harness/deerflow/runtime/journal.py#L956)

另一类是消息确实遗漏：middleware 可以直接回答工具调用，绕过 `on_tool_end`。`_reconcile_final_tool_messages()` 从本次主 Agent 的输出核对遗漏结果并补记事件；按当前 Run 的调用归属、消息可见性和身份去重，不把旧 Run 的结果重新归属。模型下一次请求前也有 consumed-result 核对入口。[journal.py:997–1061](https://github.com/bytedance/deer-flow/blob/1ba2755899518de2ee6674e2cfcec97922b68d1a/backend/packages/harness/deerflow/runtime/journal.py#L997)

### 模型请求修补与取消动作各有入口

`DanglingToolCallMiddleware` 在 `wrap_model_call` / `awrap_model_call` 用 `request.override(messages=patched)` 提供修补后的模型输入：为缺失结果补 error ToolMessage，过滤不能配对的孤立结果，并保持严格 provider 要求的顺序。这里没有通过 `Command(update=...)` 将修补列表整体写回图状态；属于模型请求视图的处理。[dangling_tool_call_middleware.py:529](https://github.com/bytedance/deer-flow/blob/1ba2755899518de2ee6674e2cfcec97922b68d1a/backend/packages/harness/deerflow/agents/middlewares/dangling_tool_call_middleware.py#L529)

worker 的 `_finish_cancellation()` 区分 `interrupt` 与 `rollback`：前者设置其自己的 interrupted 状态；后者尝试恢复运行前的 checkpoint。恢复通过 state-only mutation graph 与 accessor 的 `aupdate()` 完成，full/delta 模式处理不同；读取不到可靠回滚点会明确跳过，不伪造恢复完成。本项目的 cancelled 是终态、interrupted 是等待审批，不能直接套用上游状态名称。[worker.py:1124](https://github.com/bytedance/deer-flow/blob/1ba2755899518de2ee6674e2cfcec97922b68d1a/backend/packages/harness/deerflow/runtime/runs/worker.py#L1124)、[rollback 实现，worker.py:3404](https://github.com/bytedance/deer-flow/blob/1ba2755899518de2ee6674e2cfcec97922b68d1a/backend/packages/harness/deerflow/runtime/runs/worker.py#L3404)

### 不能确认落库时，区分未提交与结果未知

`RunJournal` 只对明确 `RunEventStoreNotCommittedError` 的批次重新缓冲；普通异常或取消造成的提交结果未知进入隔离列表，避免盲重试制造重复事件。`finish_evidence()` 等待已接受生产者写入并确认终态后才取得证据 receipt；未知结果不能获得完整 receipt。[journal.py:1408](https://github.com/bytedance/deer-flow/blob/1ba2755899518de2ee6674e2cfcec97922b68d1a/backend/packages/harness/deerflow/runtime/journal.py#L1408)、[finish_evidence，journal.py:1837](https://github.com/bytedance/deer-flow/blob/1ba2755899518de2ee6674e2cfcec97922b68d1a/backend/packages/harness/deerflow/runtime/journal.py#L1837)

worker 在证据封存失败时标记 partial evidence，并仅在持久终态已确认时授权结束流。Run 的业务结束与证据完整度分别表达。[worker.py:2330–2395](https://github.com/bytedance/deer-flow/blob/1ba2755899518de2ee6674e2cfcec97922b68d1a/backend/packages/harness/deerflow/runtime/runs/worker.py#L2330)

**审查范围内的判断**：`DbRunEventStore.put_batch()` 使用自身 SQLAlchemy session 事务，而 checkpoint 更新走独立 accessor/SDK 入口；在已读路径未发现把两者包进同一个数据库事务的做法。这不是对整个仓库所有持久化机制的否定，也不意味着可以忽略顺序、fencing 和恢复规则。[events/store/db.py:334](https://github.com/bytedance/deer-flow/blob/1ba2755899518de2ee6674e2cfcec97922b68d1a/backend/packages/harness/deerflow/runtime/events/store/db.py#L334)

## OpenClaw：原始 transcript 与可重建投影，模型请求另外修补

当前固定版本的官方文档明确，运行时 transcript 存在 SQLite。原始 transcript JSON 是事实来源，active projection 中 `context_eligible=NULL` 代表待重建；即使 seq 水位已更新也要检测未知行。启动等待 reconciliation，期间读者得到可重试的 projection-unavailable，而非猜测或把不完整投影当作就绪数据。重写与投影失效/重建在所属事务内完成。[versioning.md 的 transcript context eligibility 条款](https://github.com/openclaw/openclaw/blob/a7d05c7af04aa17ac57c994da238d0c60f058ca6/docs/reference/database-schemas/versioning.md#L703)

这属于“权威原始记录 → 派生查询视图”的一致性，不是两份独立执行状态共同决定事实。当前版本已采用 SQLite，不能直接沿用旧版 JSONL 文件就是运行时主存储的描述。[transcript hygiene 官方说明](https://docs.openclaw.ai/reference/transcript-hygiene)

`repairToolUseResultPairing()` 会按工具调用出现的位置配对，移动真实结果、补缺失 error result、去除同次调用的重复结果；`sanitizeToolUseResultPairingForModel()` 还为 OpenAI Responses 设置合成结果文本 `aborted`。修复报告返回消息视图与新增项，本身不提交数据库。provider 特定修补主要用于模型请求副本，不能由此推导原始 transcript 被全量改写。[session-transcript-repair.ts:298–390](https://github.com/openclaw/openclaw/blob/a7d05c7af04aa17ac57c994da238d0c60f058ca6/src/agents/session-transcript-repair.ts#L298)

**范围限制**：已确认 raw transcript / active projection / replay 输入之间的规则；未将所有插件 runtime、provider 私有续传状态或数据库迁移备份一并视为通用执行 checkpoint，也没有据此声称所有 runtime 使用同一事务策略。

## LangGraph：恢复图内部状态，不自动提供应用事件的一致性

官方文档说明 checkpoint 在 super-step 边界保存，节点中途的外部副作用不在该边界内；失败节点重试或崩溃恢复可能重新执行。对于“外部已完成、确认丢失”，应保留结果未知并核查外部状态，不能由本地没有结果推导工具未执行。应用须使用稳定幂等键或其他去重机制。[Fault tolerance：Retry boundaries and idempotency](https://docs.langchain.com/oss/python/langgraph/fault-tolerance#retry-boundaries-and-idempotency)

`durability="sync"` 在下一步前等 checkpoint 写完，`async` 允许与下一步并行，`exit` 到执行退出才保存。这些控制的是图自身的持久化时机，不自动把应用自有 `runs` / `run_events` 写入纳入同一事务；官网也明确建议在需要辨别“从未接受”和“接受后丢失”时，于 checkpointer 之外持久记录 admission。[Checkpointers：Durability modes](https://docs.langchain.com/oss/python/langgraph/checkpointers#durability-modes)

## DeepSeek 与 Hermes 的对照

| 问题 | DeepSeek Harness | Hermes |
| --- | --- | --- |
| 模型 history 是否独立持久化事实？ | 从 append-only event surface 派生 | 从 SQLite transcript 转成 replay messages |
| checkpoint 是否等同独立执行状态？ | 此处主要是同日志 flush；projection cache 是派生加速 | 已确认文件 checkpoint 是文件回滚；本链路未确认独立图执行 checkpoint |
| 是否容许界面/模型视图与原记录不同？ | 非消息事件不进入history；compaction改活动surface | replay删除/修补中断尾部；UI完成事件在durable结果后 |
| 跨存储一致性做法 | 日志先flush，projection cache后写；cache可落后、可丢弃重建 | canonical transcript先flush再投影UI；live/SQLite差异在写事务中对账 |
| 外部工具结果未落盘怎么办？ | 区分not-started与outcome-unknown，保留未知 | 副作用结果标unknown；先检查外部状态，避免重复副作用 |

这两个样本通过派生消息视图减少独立事实来源，说明“所有 event 必须等于所有模型消息”的要求过强。但它们**不能直接替代本项目的具体不变量**：例如审批失效与恢复、Run 终态、SDK checkpoint 是否可继续执行、业务事件是否足以判定 checkpoint 对应的提交。把某份数据降为派生视图，需要先确认它可以由另一份事实安全重建；仅在结束后发现不一致，并不自动提供恢复策略。

## 对 Shikigen 的建议与取舍（设计判断）

2026-11-13 用户选择独立提交：Run 和 checkpoint 各自保存，正常完成、取消及异常结束后只读核对本次 Run；差异明确报告，保留已提交内容，不自动双向修复。这取代此前的共享事务方案；结束检查不承诺覆盖进程在到达检查前硬崩溃的窗口。

1. 不把完整 history 与 checkpoint.messages 相等作为默认验收条件。中止正文、上下文压缩、系统消息和 provider 协议修补可能带来合法差异；先明确哪些内容必须对应、哪些仅用于显示、哪些决定是否可以继续执行。
2. 结束校验应验证本项目业务规则：Run 终态有匹配事件，已确认的工具结果不能丢失或归错 Run，审批不能在终结后重新生效，取消后旧动作不能获得执行权。不同数据域无需有相同字段或相同消息条数。
3. 正常结束、取消、错误后的检查可以作为一道校验，但不能覆盖进程硬崩溃，因为进程可能到不了检查函数；还需要启动恢复或其他明确的恢复入口，规定发现缺口时以谁为准、怎样幂等重试或拒绝继续。
4. 若继续要求 Run、消息与 checkpoint 原子提交，现有事务适配有其目的；这属于本项目主动选择的保证，并非这些样本都要求的行业前提。改成 SDK 自行持久化并在之后核对，则必须接受并处理提交间隙，不是把 `CheckpointStore` 删除后加一个检查就等价。
5. 若未来选择单一日志来源，checkpoint/上下文投影必须可验证地重建；LangGraph checkpoint 还有调度、审批、pending writes 等信息，不能默认仅凭聊天文本安全重建。该方向先需要领域与恢复设计，本文不实施这项变更。

## 调查限制

- 未运行官方测试，未验证进程重启、工具实际副作用或电源故障；源码证据不等于本机实测。
- 网络对普通沙箱 socket 拒绝；经只读提权获取官方源码。`raw.githubusercontent.com` 与少数 GitHub API 请求曾返回 429，因此改用官方 contents API获取必要文件；未继续扩检所有入口。
- DeepSeek 的 SIGKILL 测试源码在 Windows 跳过，本文没有将它记作测试通过。
- Hermes 的专门 gateway auto-continue 测试通过搜索看到了相关用例，但固定 SHA 文件下载被 429 阻断，本文结论以成功获取的固定版本实现为依据，没有将搜索中 main 的测试当作固定版本验证结果。
- LangGraph 引用的是调查当日官网能力；没有将官网最新版的所有能力视为本项目已安装版本支持。本文没有据源码阅读宣布取消、崩溃或数据损坏场景已实机通过。
