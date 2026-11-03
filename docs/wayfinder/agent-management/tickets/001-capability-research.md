---
id: agent-capability-research
title: 调查智能体主要能力与本项目缺口
parent: agent-management
labels: ["wayfinder:research"]
mode: AFK
status: closed
assignee: codex
blocked_by: []
resolution: 001-capability-research.resolution.md
---

# 调查智能体主要能力与本项目缺口

## Question

以 deer-flow、DeepSeek Harness（deepseek-ai/deepseek-harness）、OpenClaw、Hermes（NousResearch/hermes-agent）为必查样本，补充 Dify 等智能体管理产品的官方资料，调查可复用智能体的主要功能：身份与指令、模型、工具、技能、记忆与上下文、工作目录、执行与审批策略、调试、启停与默认、子智能体及长期运行。

区分配置档案、会话与运行的职责；说明哪些是普遍需求，哪些是特定产品策略。核实原调查中不精确或缺少证据的表述；检索不到的项目或功能明确标为无法核实，不类推为存在。

结合本项目实际代码列出已实现、后端能力但无管理入口、待建设与需讨论项。按“管理与会话闭环优先”的用户方向给出候选范围，扩展只作建议，不替代用户确认。

## Context

- 调查起点：[智能体与工作流调查](../../../research/agent-and-workflow-orchestration.md)。
- 新研究资产：`docs/research/agent-capabilities-and-management.md`，含调查日期、直接来源和证据限制。
- 现状资产：`docs/wayfinder/agent-management/baseline.md`，含路径与行号。
- 使用 research；研究与代码事实由分工子 agent 调查。遵循用户指令，不操作 Git、产品代码或测试。

## 研究资产

- [智能体主要能力与管理功能调查](../../../research/agent-capabilities-and-management.md)
- [现有能力基线](../baseline.md)
- [调查结论](001-capability-research.resolution.md)

