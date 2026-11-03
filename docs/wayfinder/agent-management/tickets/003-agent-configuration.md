---
id: agent-configuration
title: 确认智能体配置与能力引用规则
parent: agent-management
labels: ["wayfinder:grilling"]
mode: HITL
status: closed
assignee: codex
blocked_by: [agent-first-release-scope, agent-test-context-research]
resolution: 003-agent-configuration.resolution.md
---

# 确认智能体配置与能力引用规则

## Question

已选入首版的名称、指令、模型、工具引用、工作目录与执行策略分别如何配置？当前 Agent 的配置如何迁入首个内置智能体，哪些仍属全局设置、会话或运行事实？工具禁用、删除和来源失效如何显示和处理？编辑草稿、保存、测试及修改生效的边界如何保持一致？

以真实现有能力决定字段，不将研究产品的全部参数照搬；涉及新能力时先列出依赖与取舍，再由用户确认。

## 已有决策与待细化边界

[首版范围决议](002-first-release-scope.resolution.md)已确定本票的范围前提，不再重复确认八组功能、草稿测试是否自动保存或内置删除保护。

用户已确认基础资料、模型归属、工具来源、全局运行信息、已有 Goal 与固定委派，以及调查后的测试上下文与配置生效规则，见[配置决议](003-agent-configuration.resolution.md)。测试使用私有内存 SQLite＋内存 checkpoint；最后一轮确认结束编辑／窗口叉号的清理、子任务约束和保存校验，并明确空系统指令不补默认文本。本票结案只表示规划完成。

[测试配置与上下文调查](006-test-context-research.md)、[日常会话绑定与启停](004-conversation-lifecycle.md)与[最终布局](005-layout-stitch-handoff.md)均已完成；逐智能体工作目录、凭据管理页面和新增审批策略编辑器均未纳入首版。

## 评估资产

- [测试临时存储的成本评估](../test-storage-cost-assessment.md)：区分完全无 SQL 与内存 SQLite、共同建设成本与存储增量、可复用代码和窗口关闭边界。后续采用私有内存 SQLite＋内存 checkpoint，具体规则以配置决议为准。

