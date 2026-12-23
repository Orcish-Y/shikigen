# 手动压缩时能否给 `/compact` 附加提示

调查日期为 2026-12-22。以下结论依据当日可见的官方文档和上游分支源码，未逐个实测发行版。命令入口、版本和所用压缩引擎都可能影响行为。

五个样本中，Claude Code、OpenClaw 的文本命令和 Hermes Agent 支持指定本次摘要的重点。DeepSeek Harness 的内置压缩插件和 Codex CLI 的终端界面只支持无参 `/compact`。不同入口对附加文字的处理有差异，详见[命令调用路径](compact-command-routing.md)。

| Agent | 能否追加提示 | 命令的实际用途与依据 |
| --- | --- | --- |
| Claude Code | 可以 | `/compact [instructions]` 总结当前对话以释放上下文空间，附加说明指定摘要重点。[官方命令参考](https://code.claude.com/docs/en/commands) |
| OpenClaw | 文本命令支持 | 文本指引最多 800 个字符。所查 Control UI 专用分支没有传递附加文字。自定义上下文引擎可以接管压缩。[官方压缩文档](https://docs.openclaw.ai/concepts/compaction#when-compaction-runs) · [Control UI 分派](https://github.com/openclaw/openclaw/blob/0fc889fc21c40ba3c9b2f2102e8e1132cf368c1f/ui/src/pages/chat/chat-command-executor.ts#L126-L190) |
| Hermes Agent | 可以 | `/compact` 是 `/compress` 的别名，可直接跟主题。内置摘要提示要求模型详写相关的路径、报错和决策，略写无关内容。若目的是原样保留最近 N 轮，可用单独的 `/compress here N` 语法。[命令注册](https://github.com/NousResearch/hermes-agent/blob/main/hermes_cli/commands.py#L110-L111) · [命令参考](https://hermesagent.com/docs/reference/slash-commands) · [摘要提示](https://github.com/NousResearch/hermes-agent/blob/main/agent/context_compressor.py#L3275-L3280) |
| DeepSeek Harness | 不支持摘要指引 | 命令插件收到参数时返回用法提示。SDK 的 `query()` 只识别无参压缩，带参数可能被当成普通消息。[插件用法](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/compaction/command-compact/README.md#using-the-command) · [SDK 识别条件](https://github.com/deepseek-ai/deepseek-harness/blob/9e7a0955611d0ce6ad198b8b750cbb90ee1d120b/packages/sdk/server/src/query-input.ts#L14-L27) |
| Codex CLI | 不可以 | 终端界面将 `/compact` 定义为总结对话，但允许行内参数的命令列表中没有 `Compact`。此判断只覆盖该终端入口。[命令说明](https://github.com/openai/codex/blob/main/codex-rs/tui/src/slash_command.rs#L100) · [行内参数判断](https://github.com/openai/codex/blob/main/codex-rs/tui/src/slash_command.rs#L177-L206) |

## 如何写提示

例如，在支持附加提示的入口输入 `/compact 重点保留登录失败的复现步骤、排除过的原因、关键报错和待验证假设，简写环境搭建过程`。这句话告诉摘要模型，后续排查需要哪些信息。要让 Agent 继续跑测试，应在压缩后另发任务。

指明重点也不能保证任意日志逐字进入摘要。以 Hermes 为例，内置提示建议将约 60% 至 70% 的摘要预算用于指定主题，仍要求隐去凭据。原文保留由另外的规则决定，例如 OpenClaw 内置检查点对用户消息有专门的原文保留机制。[Hermes 摘要提示](https://github.com/NousResearch/hermes-agent/blob/main/agent/context_compressor.py#L3275-L3280) · [OpenClaw 检查点内容](https://docs.openclaw.ai/concepts/compaction#what-the-checkpoint-holds)
