---
id: context-compaction-auto-setting
title: 确定自动压缩的默认开启方式
parent: context-compaction
labels: ["wayfinder:grilling"]
mode: HITL
status: closed
assignee: codex
blocked_by: []
resolution: 002-auto-compaction-setting.resolution.md
---

# 确定自动压缩的默认开启方式

## Question

自动压缩需要额外一次摘要模型调用，会增加用量和等待时间。首版是否沿用草案的智能体级「自动压缩」开关，新旧配置默认开启、子 Agent 继承开关、关闭后仍加载既有摘要？讨论模型容量未知及会话绑定的智能体已停用时，自动和手动入口各自如何表现。见[配置和观察](../plan.md#配置和观察)。
