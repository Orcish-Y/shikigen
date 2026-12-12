---
id: context-compaction-official-summarization
title: 确定官方摘要中间件的接入方式
parent: context-compaction
labels: ["wayfinder:grilling"]
mode: HITL
status: closed
assignee: codex
resolution: 003-official-summarization.resolution.md
blocked_by: [context-compaction-active-turn-retention, context-compaction-auto-setting]
---

# 确定官方摘要中间件的接入方式

## Question

采用 LangChain 官方摘要中间件后，如何根据智能体配置装配中间件，确定压缩时机和原文保留范围，并在保留完整聊天历史的同时保存压缩结果、记录运行事件？等待审批期间修改开关的兼容性由谁处理？
