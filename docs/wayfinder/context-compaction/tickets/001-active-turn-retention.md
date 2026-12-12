---
id: context-compaction-active-turn-retention
title: 确定长工具链的原文保留边界
parent: context-compaction
labels: ["wayfinder:grilling"]
mode: HITL
status: closed
assignee: codex
blocked_by: []
resolution: 001-active-turn-retention.resolution.md
---

# 确定长工具链的原文保留边界

## Question

同一个用户请求中的工具链超过预算时，哪些消息需要继续原样发送给模型？已完成的较早工具调用组可以整组进入摘要。需要确认把最近 10 次对话模型调用作为软目标，以及为当前用户请求、当前仍需模型消费的最新工具组保留原文的取舍。用十几次小工具调用、少量大工具结果和单个超大工具结果三个场景检查这个边界。
