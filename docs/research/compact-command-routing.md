# /compact 从输入到摘要的调用路径

调查日期为 2026-12-22。以下按官方源码追踪手动压缩，未运行上游发行版。判断一个入口是否启动普通对话轮次时，分别看它有没有提交用户消息、记录什么执行状态，以及谁发起摘要请求。

## 如何判断是否进入普通对话

输入框、客户端请求和后端任务是三个不同的环节。共用输入框时，客户端可以在发送前把命令交给专用接口。共用 SDK 方法时，服务端也可以先识别命令，再决定是否提交用户消息。压缩可能产生操作 ID、忙碌状态、进度通知和摘要模型用量，这些证据都不足以证明系统创建了普通对话 Run。

| 入口 | 在哪里分流 | 手动压缩使用的路径 |
| --- | --- | --- |
| Codex CLI | 终端解析命令 | 专用 RPC 和压缩任务，复用进度通知 |
| OpenClaw Control UI | 聊天页解析本地命令 | 专用会话 RPC |
| Claude Agent SDK | 共用 `query()`，由 Claude Code 内置命令处理 | SDK 调用有结果，内部 Run 的创建顺序未公开 |
| DeepSeek Harness | Web 输入框或 SDK 的 `query()` | 命令执行器与会话维护任务 |
| Hermes Agent | CLI 输入循环或 TUI 命令处理器 | 直接压缩或调用会话 RPC |

斜杠只是一种输入形式。以 Claude 为例，内置命令可以直接执行程序逻辑，技能也可以展开成需要模型执行的提示。以下结论限定在手动压缩及列出的入口，不能推广到所有斜杠命令。[Claude Agent SDK 命令分类](https://code.claude.com/docs/en/agent-sdk/skills)

## Codex CLI

1. 终端在 `SlashCommand::Compact` 分支显示压缩状态，调用 `app_event_tx.compact()`，生成专门的 `AppCommand::compact()`。[命令分派](https://github.com/openai/codex/blob/main/codex-rs/tui/src/chatwidget/slash_dispatch.rs#L410-L428) · [终端事件发送](https://github.com/openai/codex/blob/main/codex-rs/tui/src/app_event_sender.rs#L239-L241)
2. 普通用户输入使用 `turn/start`。手动压缩使用 `thread/compact/start`，参数是已有的 `threadId`。服务端立即确认，后续通过同一线程的 `turn/*` 和 `item/*` 通知报告进度，其中有 `contextCompaction` 的开始和完成。[TUI 请求](https://github.com/openai/codex/blob/main/codex-rs/tui/src/app_server_session.rs#L2761-L2774) · [官方协议](https://developers.openai.com/codex/app-server/)
3. 核心将任务区分为 `TaskKind::Compact`，根据配置执行相应的压缩逻辑。这里能确认有专门的任务生命周期，不能把收到 `turn` 通知直接解释为模型收到了一条普通提问。[CompactTask](https://github.com/openai/codex/blob/main/codex-rs/core/src/tasks/compact.rs#L13-L90)

## OpenClaw

**Control UI 在普通聊天请求发出前识别命令。** `handleSendChat()` 解析输入，`compact` 在本地命令列表中。匹配后交给 `dispatchChatSlashCommand()`。这里的“本地”表示由前端决定如何调用后端，摘要仍由后端生成。[命令列表](https://github.com/openclaw/openclaw/blob/0fc889fc21c40ba3c9b2f2102e8e1132cf368c1f/ui/src/lib/chat/commands.ts#L146-L160) · [发送分支](https://github.com/openclaw/openclaw/blob/0fc889fc21c40ba3c9b2f2102e8e1132cf368c1f/ui/src/pages/chat/chat-send-submit.ts#L371-L520)

- 普通聊天请求走 `chat.send`。压缩走 `executeCompact()`，调用 `sessions.compact`。网关为本次操作分配 `operationId`，在模型压缩路径中将它作为 `runId` 传给专用压缩函数。该 ID 用于追踪这次操作。[聊天请求](https://github.com/openclaw/openclaw/blob/0fc889fc21c40ba3c9b2f2102e8e1132cf368c1f/ui/src/pages/chat/chat-send-request.ts#L176) · [命令执行器](https://github.com/openclaw/openclaw/blob/0fc889fc21c40ba3c9b2f2102e8e1132cf368c1f/ui/src/pages/chat/chat-command-executor.ts#L126-L190) · [网关](https://github.com/openclaw/openclaw/blob/0fc889fc21c40ba3c9b2f2102e8e1132cf368c1f/src/gateway/server-methods/sessions-compact.ts#L275-L359) · [压缩调用](https://github.com/openclaw/openclaw/blob/0fc889fc21c40ba3c9b2f2102e8e1132cf368c1f/src/gateway/server-methods/sessions-compaction-runner.ts#L143-L190)
- 通过消息渠道收到文本命令时，服务端的 `handleCompactCommand()` 识别前缀、提取附加指引、调用 `compactEmbeddedAgentSession()`，再返回 `shouldContinue: false` 结束处理。命令可以经过消息接收和调度环节，同时跳过正常回答。[入口和参数](https://github.com/openclaw/openclaw/blob/0fc889fc21c40ba3c9b2f2102e8e1132cf368c1f/src/auto-reply/reply/commands-compact.ts#L93-L145) · [压缩与返回](https://github.com/openclaw/openclaw/blob/0fc889fc21c40ba3c9b2f2102e8e1132cf368c1f/src/auto-reply/reply/commands-compact.ts#L324-L470)

两条路径传参也有差异。所查 Control UI 的 `compact` 分支只传会话键和上下文，未转交解析出的 `args`。文本处理器则明确使用 `customInstructions`。因此[官方命令说明](https://docs.openclaw.ai/tools/slash-commands)中的附加指引不能推断为所有客户端都支持。

## Claude Agent SDK

官方示例先通过 `query()` 建立对话，随后在继续同一会话的选项下把 `/compact` 传给同一个方法。文档明确将其归为 Claude Code 进程中的内置命令。实际发生压缩后，客户端收到 `compact_boundary` 系统消息。如果历史太短，调用仍可返回成功和原因，但没有该边界消息。[官方 SDK 示例](https://code.claude.com/docs/en/agent-sdk/skills#compact-history-with-compact) · [手动压缩钩子](https://code.claude.com/docs/en/hooks#precompact)

公开资料能确认 SDK 入口和返回事件，无法据此判断 Claude Code 内部是否在识别命令前创建某种持久化运行记录。该结论也不适用于直接向模型的 Messages API 发送命令文本。

## DeepSeek Harness

**Web 在输入框分流，SDK 则取决于调用的方法。** 两条命令路径最终都交给宿主的命令注册表。

- Web 的 `matchEnter()` 查当前会话的命令目录。对已注册的无参 `/compact`，它消费输入并调用 `runDetached()`，再经 `remote.commands.execute(sessionId, line, attachments)` 交给宿主。[输入匹配](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/client/ui-commands/src/client/service.ts#L310-L357) · [命令提交](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/client/ui-commands/src/client/service.ts#L409-L464)
- SDK 服务端的 `query()` 同时接收命令和对话。它取第一个文本块，用 `queryCommand()` 核对当前 Agent 上注册的内置命令身份。无参 `/compact` 命中后返回 `kind: 'command'`，执行失败也不会再发送用户消息。带参数的 `/compact 主题` 不匹配，会落入 `prompt()`。直接调用 `prompt()` 也会创建用户消息并调用 `agent.followup()`。因此，即使输入完全相同，选用的 SDK 方法也会改变行为。[识别条件](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/sdk/server/src/query-input.ts#L14-L27) · [两种 SDK 方法](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/sdk/server/src/server.ts#L363-L438)

**命令有执行记录，手动压缩没有普通对话轮次。** `commands.execute()` 解析命令，分配 `commandId`，在会话日志写入 `command/run` 和 `command/done`。命令文本和执行结果不进入模型历史。插件的 `executeCompact()` 在收到参数时返回用法提示，无参时调用 `compactNow(agent, signal, commandId)`。成功结果用 `sourceEventSeq` 指向摘要事件。[执行器](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/interaction/commands/src/index.ts#L330-L390) · [命令插件](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/command-compact/src/index.ts#L59-L78) · [日志与模型历史](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/command-compact/README.md#model-experience)

默认后端在 `agent.runMaintenance()` 中选择旧历史，没有可压缩范围便直接返回。选中范围后，以 `turn: null` 记录独立的压缩过程，默认摘要器通过 `ctx.llm.stream()` 发起辅助请求。成功后用摘要替换所选历史，保留近期内容。压缩期间新提交的普通提示会排队。[维护任务](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/compaction-basic/src/index.ts#L437-L468) · [压缩事件](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/compaction-basic/src/region.ts#L205-L246) · [摘要请求](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/compaction-basic/src/summarizer.ts#L92-L143) · [历史替换与排队](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/compaction/command-compact/README.md#what-happens-to-the-conversation)

## Hermes Agent

**Python 交互 CLI 在进入 `chat()` 前分流。** 输入循环检测斜杠命令，调用 `_tui_run_slash_input()` 和 `process_command()`。注册表把别名 `/compact` 解析为 `/compress`，分派给 `_manual_compress()`。该处理器直接处理当前历史，没有生成要交给 `chat()` 的后续消息，输入循环就此返回。直接调用 Python 的 `AIAgent.run_conversation(user_message=...)` 则进入普通对话循环，不能依赖 CLI 代为识别命令。[输入分支](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/hermes_cli/cli_tui_runtime_mixin.py#L157-L212) · [别名](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/hermes_cli/commands.py#L118-L119) · [分派表与处理器](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/cli.py#L1147-L1234) · [Python 对话入口](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/agent/turn_facade.py#L181-L199)

**TUI 网关可以把会话标为忙碌。** TypeScript 终端的 `compress` 处理器按连接类型调用会话控制接口或 `session.compress` RPC。后者在进程内执行时用 `_manual_compress_turn()` 暂设 `running` 和 `_manual_compress_active`，结束后恢复状态并处理排队的提示。这段代码用于阻止并发修改历史，不能据此认定创建了普通对话轮次或独立的持久化 Run 记录。[终端分派](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/ui-tui/src/app/slash/commands/session.ts#L307-L320) · [RPC 处理器](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/tui_gateway/methods_session.py#L1979-L2001) · [会话互斥与历史更新](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/tui_gateway/session_compression.py#L235-L309)

**两条路径都可调用 `compress_now()`。** CLI 从命令参数解析摘要重点，传入现有历史。手动执行时，`compress_now()` 以 `force=True` 调用 `agent._compress_context()`。内置压缩器需要生成新摘要时，调用 `_call_summary_llm()`，使用 `task="compression"` 的辅助模型请求。历史太短、仅预览或复用已准备好的摘要时，可能没有新请求。成功后更新会话历史，存储层支持原会话归档和切换到后续会话两种方式。[CLI 处理器](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/hermes_cli/cli_session_mixin.py#L989-L1049) · [共享压缩入口](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/agent/conversation_compression_manual.py#L80-L149) · [压缩引擎](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/agent/conversation_compression.py#L2781-L2791) · [摘要调用](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/agent/context_compressor.py#L3326-L3362) · [历史持久化](https://github.com/NousResearch/hermes-agent/blob/0e21d1ea7300e937ae786fd5fc9b66e82afd4e80/agent/conversation_compression.py#L3440-L3558)

## Shikigen 第五票的取舍

调研时曾建议在创建 Run 前分流，并采用独立的 JSON 接口。2026-12-22 更新的[第五票设计](../wayfinder/context-compaction/thread-manual-compaction-design.md)选择让用户命令拥有自己的 Run，以复用现有会话互斥、SSE、取消、用量和 checkpoint 结算。

[前端发送入口](../../frontend/src/conversation-state.ts#L615)与[普通聊天路由](../../app/routes/run.py#L111)照常提交消息。[创建事务](../../packages/harness/shikigen/runtime/run_transitions.py#L76)保存用户命令，随后由主图中间件在对话模型调用前识别并处理，结束本次执行。创建 Run 和调用普通对话模型是两个独立的决策。
