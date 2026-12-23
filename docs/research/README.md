# 调查与技术参考

原调查合并为三个主题。这里浓缩历史证据，不重新核验上游；使用具体 API 前按所用版本复核。已经采用的项目契约见 [project.md](../project.md)，完整原文、调查日期及全部来源保留在 [归档](../archive/README.md)。

| 主题 | 入口 | 适用开发问题 |
| --- | --- | --- |
| 持久化与运行边界 | [persistence-and-runtime.md](persistence-and-runtime.md) | checkpoint、消息事实、run 协调、审批恢复、SSE 重连由谁负责 |
| 子 Agent 与多会话 | [subagents-and-sessions.md](subagents-and-sessions.md) | agent-as-tool、独立 child 身份、控制工具、后台执行和跨重启恢复 |
| MCP 配置与启动 | [mcp.md](mcp.md) | 配置校验、工具发现、启动延迟、稳定工具快照和失败隔离 |
| 沙箱与工具执行隔离 | [sandbox-and-execution-isolation.md](sandbox-and-execution-isolation.md) | 控制面与执行面分离、Docker/OS 沙箱、多租户边界与命令爆炸半径控制 |

以下是开发指导与机制依据，保留原文：

- [LangGraph 标识：run_name / tags / metadata / namespace / run_id](langgraph-identifiers.md)
- [状态存储：State / Runtime Context / Messages / Middleware / Store / 外部缓存](runtime-context-and-storage-strategy.md)
- [Windows 托管与数据独占机制](windows-backend-lifecycle-mechanisms.md)

## 新增调查

- [`/compact` 从输入到摘要的调用路径](compact-command-routing.md)（2026-12-22）对照五个 Agent 的命令识别位置、消息接口、压缩任务及进度事件。

- [主流 Agent 的 `/compact` 命令与摘要指引](compact-command-guidance.md)（2026-12-22）对照 Claude Code、OpenClaw、Hermes Agent、DeepSeek Harness 和 Codex CLI，区分摘要重点、原文保留和后续任务。

- [主流 Agent 实例生命周期：缓存复用 vs 按次创建](agent-instance-lifecycle-and-caching.md)（2026-11-27）：对照 deer-flow、DeepSeek Harness、OpenClaw、Hermes 与 Shikigen，比较按次装配、Session 级常驻与按配置签名缓存三种模式，以及真正需要缓存的资源边界。

- [子 Agent 聊天记录持久化](subagent-transcript-persistence.md)（2026-11-22）：对照 DeepSeek Harness、OpenClaw、Hermes 与 deer-flow，区分子会话 transcript、步骤事件投影、父会话结果和执行恢复；记录官方滚动资料的版本限制。

- [子智能体的工具来源与权限上限](subagent-tool-authority.md)（2026-11-16）：核对DeepSeek Harness、Hermes、deer-flow、LangChain、Deep Agents、Claude Code和OpenClaw，区分默认继承、独立专家工具与实际执行权限；关联本期固定子类型工具规则及下一轮已保存目标／多层委派规划。

- [LangGraph 子智能体审批与恢复](langgraph-subagent-approval-resume.md)（2026-11-16）：核验官方 agent-as-tool 审批示例、中断冒泡、顶层按 Interrupt ID 恢复、节点重入及副作用边界，并对照已安装版本；明确工具间接子图的中断传播与递归状态查看是两种能力，供第07票实施使用。

- [智能体测试上下文与配置修改调查](agent-test-context-and-config-changes.md)（2026-10-31）：核验 Dify、Coze Studio、Copilot Studio 等构建测试的多轮上下文、配置生效和重置规则，区分预览、运行时会话及证据限制；本项目规则见已完成的[配置决策](../wayfinder/agent-management/tickets/003-agent-configuration.md)。

- [智能体主要能力与管理功能调查](agent-capabilities-and-management.md)（2026-10-31）：核验 deer-flow、DeepSeek Harness、OpenClaw、Hermes 与 Dify 的主要能力，纠正旧稿的架构定性，区分配置档案、会话和运行；首版功能确认见[智能体决策地图](../wayfinder/agent-management/map.md)。

- [Python 源码编辑与前端静态分析](python-editor-static-analysis.md)（2026-10-15）：比较 CodeMirror／Lezer、Monaco／Pyright、Pyodide 和 Tree-sitter，附隔离样例与存储测量。CodeMirror 6 + Lezer 已采用，后端保留权威复核；现行能力见[工具库指南](../wayfinder/tools-workflow/README.md)。

- [智能体与工作流编排架构调查](agent-and-workflow-orchestration.md)（2026-10-25）：对照 DeepSeek Harness、OpenClaw、Hermes、deer-flow/LangGraph、Dify、Coze 与 AutoGen Studio，分析 Agent 与 Workflow 在前端的独立性、功能清单与异同点，并附 Shikigen 落地建议。

- [工具配置字段与适配器调查](tool-configuration-fields.md)（2026-10-12）：对照 LangChain、Dify、AutoGen、Claude Code 与 MCP/OpenAPI，区分共有定义、连接配置、自动发现与导入字段。原始产品取舍见[规划地图](../wayfinder/tools-workflow/map.md)，当前实现及范围调整见[工具库指南](../wayfinder/tools-workflow/README.md)。

[返回文档导航](../README.md)
