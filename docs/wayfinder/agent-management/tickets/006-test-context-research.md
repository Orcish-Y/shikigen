---
id: agent-test-context-research
title: 调查智能体测试上下文与配置修改的生效规则
parent: agent-management
labels: ["wayfinder:research"]
mode: AFK
status: closed
assignee: codex
blocked_by: []
resolution: 006-test-context-research.resolution.md
---

# 调查智能体测试上下文与配置修改的生效规则

## Question

主流智能体构建产品的测试／预览是否携带同一测试会话此前的消息上下文？编辑系统指令、模型或工具后继续发送时，是沿用旧配置、应用新配置并保留历史，还是自动重置？新建测试、重置、收起测试面板及跨测试历史的语义分别是什么？

用户在配置讨论中明确要求先调查此项，尚未接受“一次测试会话固定配置，修改后重新测试并清空上下文”的建议。

以官方文档与第一方源码为证据，优先调查 Dify、Coze、Copilot Studio、Flowise／Langflow 等有构建与测试界面的产品；同时核对本项目既定样本 deer-flow、DeepSeek Harness、OpenClaw、Hermes 是否真的存在可比较的配置测试界面。没有专门测试界面的运行时会话机制不能充作测试 UI 的事实。

分别说明可见历史、实际传给模型的上下文、持久化、长期记忆和配置生效时机；对未找到证据的细节明确留空，不以普通会话行为推断预览行为，不声称少量样本构成市场占比。

## Context

- 支持[确认智能体配置与能力引用规则](003-agent-configuration.md)的测试配置决策。
- 使用 research，由背景子 agent 调查，主 agent 核对关键来源。
- 输出：[智能体测试上下文与配置修改调查](../../../research/agent-test-context-and-config-changes.md)。
- 不操作 Git、不实施产品代码、不运行产品测试；调查结论不替代用户对本项目行为的确认。

## 研究资产

- [智能体测试上下文与配置修改调查](../../../research/agent-test-context-and-config-changes.md)
- [调查结论](006-test-context-research.resolution.md)
