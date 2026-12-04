# 子 Agent 聊天记录如何持久化

调查日期：2026-11-22。范围：DeepSeek Harness、OpenClaw、Hermes、deer-flow 的子 Agent 消息、身份、查询和恢复边界。本文补充 [子 Agent 与多会话](subagents-and-sessions.md)，不覆盖其历史调查日期。

版本限制：核验官方滚动文档及 GitHub `master`（DeepSeek）/`main`（Hermes、deer-flow）。本次未取得固定 commit SHA；DeepSeek／Hermes 优先采用 GitHub 正文；deer-flow 依据 raw main 的可读快照并引用对应 blob 路径（worker 抓取于当天、executor 为三天前、step_events 为上月）。快照抓取日期不同，未完成同 SHA 一致性核验，不能将全部证据视作同一版本。结论是静态源码／文档研究，未运行这些项目；“已确认”指来源明确支持，“未确认”不代表不存在。

## 先区分保存了什么

父上下文收到的最终摘要、用于展示的子步骤事件、可重建模型上下文的子会话历史，以及能恢复执行的运行状态，是四种不同东西。后面三者不能从前一种推导；即使历史完整，也不能据此承诺从工具副作用发生一半的位置继续执行。

| 项目 | 已确认的子历史载体 | 身份与查询 | 恢复边界 |
| --- | --- | --- | --- |
| DeepSeek Harness | 本地 child 使用独立 Session 无损事件日志；外部 backend 另论 | Session ID、父 Session header、父 catalog | 本地可冷恢复；Activation 队列不是持久 mailbox |
| OpenClaw | 独立 child session 的持久 transcript | child session key；面板、info、log/history | session 可继续；重启不自动独立恢复运行中的 child |
| Hermes | 保存的 child transcript、同 profile 会话存储与 durable child record | subagent ID、session ID、父归属；live list 和存储查找 | continue 重建 child；自动恢复默认关闭 |
| deer-flow | 持久 run events 中的有界 subagent.step 展示投影 | 父 thread/run、task_id、message_index | 不能把步骤事件等同无损历史或执行 checkpoint |

各行证据与限制见下文；此表不表示四者具备相同保证。

## DeepSeek Harness：本地子会话保存原始事件，外部子执行不承诺本地完整记录

**已确认：**Session 是追加事件日志，模型消息从日志派生；持久化契约要求事件无损，assistant attempt 包含原始带时间流片段。它保存的范围超过“最终摘要”。后端包括每会话逻辑 JSONL（默认 Zstandard frame）以及可选 SQLite；`append` 是 best-effort，`flush` 才是耐久屏障。[Session 的事实源与耐久契约](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/session.md#durability-contract)、[后端与 flush](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/persistence.md#the-backend)

本地 child header 有 `id`、`parentSession`、`origin: 'subagent'`、`delegationDepth`；父 Session 另写 `subagent/catalog`，因此关系查询不需要靠摘要文本猜测。`listDescendants()` 递归读父 catalog；日志读取经 Session handle，观察与激活分开。模型侧 parent delivery 的本地 child 要求 persistence，workflow caller delivery 可以使用临时本地 Session，所以不能笼统说每次委派必落盘。[持久元数据](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/persistence.md#sessionheader--metadata-beside-the-log)、[交付、catalog 与发现](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/subagent/subagent/README.md#messaging-interrupting-and-discovering)

**恢复与生命周期：**本地 child 可根据保存的 descriptor／preset 冷恢复。崩溃留下的未闭合 turn 会补缺失 tool error 和 interrupted closers；这不是重放未完成工具副作用。Activation 的 inbox／ownership graph 仅进程内；已接受但尚未进入日志的 prompt 可能丢失，不会自动重放。ACP、DSH SDK、Codex、Claude Code 外部 provider 没有本地 child Session，不接受 follow-up；父 catalog 留存也不等于本地留有其完整内部 transcript。释放 activation 与删除历史不同；本次未确认统一保留 TTL／自动历史删除政策。[恢复语义](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/persistence.md)、[当前限制与外部 backend](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/subagent/subagent/README.md#known-limitations-and-deferred-work)

## Hermes：子 transcript 与可恢复记录分开保存

**已确认：**每个 child 是独立对话，通常仅最终摘要进入父上下文。实现为 child 打开同 profile 的独立 store handle，避免父生命周期先关闭连接而丢失 child flush；保留 `session_id`、`subagent_id`、父 session 归属与 `_delegate_from` 标记，并允许 live registry 消失后按保存标记找到 transcript。持久化未配置或打开失败时存在禁用 child persistence 的分支，不能宣称所有运行环境必存。[委派源码：`_open_child_session_db`、`_build_child_agent`](https://github.com/NousResearch/hermes-agent/blob/main/tools/delegate_tool.py)

`delegate_task(action='list')` 返回 live transcript path；`continue` 从保存的 transcript 加载历史，在同 subagent/session 上追加新一轮，另有新 `delegation_id`。profile 的 `state.db` 保存 durable child record，使重启后仍可继续。这里确认了可用于继续对话的保存历史，**未确认**原始 provider 流、全部 reasoning 字段和附件字节均无损保存，也未固定当前 SQLite 表结构。[继续对话与跨重启恢复](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/delegation.md#steering-a-running-subagent)、[会话存储迁入 persistence/sqlite 的说明](https://github.com/NousResearch/hermes-agent/blob/main/hermes_state_common.py)

**恢复与清理：**普通 delegate 的历史落库、`continue` 的重建路径、可选自动恢复是不同层次：不能因为存在 resumable 模块就声称每次普通调用都自动恢复。continue 重建模型／provider／profile 路由和工具，原 child 后台进程不会复活；`auto_resume` 默认关闭。文档要求最后工具缺少结果且副作用无法确认时不要盲目重做。可恢复记录／worktree pin 默认 TTL 48 小时、每 profile 上限 32；这不是 transcript 的同期限删除承诺，停止等待恢复时 transcript 仍在。本次未确认聊天历史统一清理 TTL。[恢复模式、默认值与保留边界](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/delegation.md#automatic-resume-delegationauto_resume-opt-in)、[durable resumable 实现](https://github.com/NousResearch/hermes-agent/blob/main/tools/delegate_tool_resumable.py)

## OpenClaw：独立持久会话，不等于运行中的 child 自动重启

**已确认：**child 使用 `agent:<agentId>:subagent:<uuid>` 独立 session；run 结束不意味着 session 结束，父会话 Subagents 面板可读已保存 transcript，持久可见 child 还可单独交互。`info` 展示 session ID、transcript path 和 cleanup；`log` 可包含工具。`sessions_history` 是有界、安全过滤的读取视图，不能以返回内容证明底层只有这些消息。[子 Agent 会话](https://docs.openclaw.ai/tools/subagents)、[查询命令与过滤视图](https://docs.openclaw.ai/tools/subagents/slash-command)

当前文档把 runtime rows 和 transcript 放在 `~/.openclaw/agents/<agentId>/agent/openclaw-agent.sqlite`，归档在 `sessions/`；旧 `sessions.json` 是迁移来源，不能沿用“当前全是 JSONL”的旧结论。Gateway 重启恢复主要由 root 接收正常 system input；运行中的 child 安静停止，并不独立自动 resume，root 再检查／发送消息／重新 spawn。历史存在与任意执行点自动恢复仍是两回事。[会话存储及 Gateway restart recovery](https://docs.openclaw.ai/concepts/session)

**清理：**`cleanup` 默认 `keep`；`delete` 在 announce 后归档，keep 遵循正常 idle/archive 规则，归档不等于立即永久删除。官方部分 thread-bound 页面仍出现旧 JSONL 描述，与当前 SQLite 会话页存在版本差异；本次不把它们强行拼成统一物理删除流程。[工具 cleanup 契约](https://docs.openclaw.ai/tools/subagents/tool-reference)

## deer-flow：可持久查询的步骤投影，需要和完整 transcript 区分

**已确认：**当前 `step_events.py` 把 assistant／tool 步骤转为 `subagent.step`；正文及大工具参数默认最多 8192 字符，并携带 `task_id`、`message_index`。worker 补父 `thread_id`／`run_id`，缓冲后调用 `RunEventStore.put_batch`，默认 25 条阈值、terminal 尽快 flush，finally 再 flush。未提供 store 时 no-op，flush 失败记录日志，属于 best-effort。它显然比“只把最终摘要传回父 Agent”多，但截断投影不足以宣称完整无损消息都保存。[步骤事件编码](https://github.com/bytedance/deer-flow/blob/main/backend/packages/harness/deerflow/subagents/step_events.py)、[worker 的 `_SubagentEventBuffer` 与 finally flush](https://github.com/bytedance/deer-flow/blob/main/backend/packages/harness/deerflow/runtime/runs/worker.py)

executor 存在 `checkpoint_runtime()` 与 `checkpointer=None if history_runtime is not None else False` 条件分支；native runtime 有 `supports_resume=False` 限制。本次未完整取得 checkpoint scope 实现，因此**未确认**每种 child 路径的历史/checkpoint 保留范围，也不下“所有子 Agent 都没有 checkpoint”的结论。步骤事件重放用于观察，与恢复 child 执行分开评估。[executor 的 history runtime 与恢复分支](https://github.com/bytedance/deer-flow/blob/main/backend/packages/harness/deerflow/subagents/executor.py)

## 对本项目的设计启发

以下是根据上述机制作出的设计建议，不是上游保证，也不直接修改当前项目契约：

- 若目标是“能展开看子聊天”，先定义独立 child 身份、父子归属和保存消息范围；父摘要只做结果交付。
- 若需要继续对话，保存可重建的 child history 和配置，并把每次执行与长期 child 分开建模。
- 为消息写入、查询投影、保留策略、恢复意图分别定义契约；有界展示不能充当无损事实源。
- 恢复验收单独覆盖最后工具结果缺失、已接收未落盘消息和进程重启，不能只测“历史还能打开”。

静态检查范围：来源是否为官方、术语及证据边界、相对链接和 Markdown 表格；未运行产品测试。
