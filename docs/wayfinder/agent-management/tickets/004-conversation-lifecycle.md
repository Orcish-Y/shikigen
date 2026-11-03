---
id: agent-conversation-lifecycle
title: 确认默认智能体、会话绑定与启停行为
parent: agent-management
labels: ["wayfinder:grilling"]
mode: HITL
status: closed
assignee: codex
blocked_by: [agent-first-release-scope]
resolution: 004-conversation-lifecycle.resolution.md
---

# 确认默认智能体、会话绑定与启停行为

## Question

“新会话”主按钮与右侧智能体菜单如何分工？默认智能体改变对已有与空白会话有何影响？会话何时绑定智能体、能否切换、配置修改何时生效？已有会话如何识别为当前内置智能体？

启用／停用分别限制新会话、既有会话下一轮、运行中任务与等待审批的运行到什么程度？停用或删除默认智能体时如何处理，全部停用时如何创建会话？历史消息与运行事实如何继续可读？

通过具体场景决定用户行为；尚未讨论的策略不能以助手推荐代替确认。

## 已有决策与待细化边界

[首版范围决议](002-first-release-scope.resolution.md)已确定功能范围与内置保护，本票继续决定其具体生效行为。包括停用智能体能否显式测试，以及内置身份、默认指定和会话归属之间的关系。

[配置决议](003-agent-configuration.resolution.md)已确认测试仅在当前编辑期间以内存保留，离开编辑页／切换／窗口叉号时停止并在执行收尾后清理；仅收起抽屉或最小化窗口保留测试。本票沿用该结果，并继续决定日常会话的绑定、运行与启停规则，以及停用智能体能否显式测试，不重复确认已解决的测试清理流程。

## 决议

[会话生命周期决议](004-conversation-lifecycle.resolution.md)记录已经用户确认的会话归属、默认失效、启停、删除与旧会话接入规则，以及新运行和审批继续均读取最新已保存配置的行为。票据结案只表示规划完成；最终布局也已通过[布局与 Stitch 交接](005-layout-stitch-handoff.md)确认。

