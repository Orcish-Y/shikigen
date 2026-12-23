---
id: context-compaction
title: 上下文压缩首版决策地图
labels: ["wayfinder:map"]
status: closed
assignee: codex
---

# 上下文压缩首版决策地图

## Destination

确定 Shikigen 本地应用的上下文压缩方案，覆盖主 Agent、固定子智能体的自动压缩，以及聊天页对空闲会话的手动压缩。

## Notes

- 首版决策已确认。开发按[首版开发方案](plan.md#开发顺序与验收)中的五张开发票推进，先做主 Agent 自动压缩长会话。
- 使用[本地 tracker](tracker.md)和[领域词汇](../../../GLOSSARY.md)。本地 PRD 和开发票位于 `.scratch/context-compaction/`。后续产品决策用 grilling 和 domain-modeling 逐项确认。
- 本地应用复用已有会话锁。用真实 DeepSeek 长工具轮验证中文内容、大工具结果和供应商消息格式。

## Decisions so far

- [确定长工具链的原文保留边界](tickets/001-active-turn-retention.resolution.md) · 同一轮内允许压缩较早的完整工具组，保护当前任务和下一步所需的工具结果。保留数量以最新决议为准。
- [确定自动压缩的默认开启方式](tickets/002-auto-compaction-setting.resolution.md) · 新旧智能体默认开启，固定子智能体继承设置，手动压缩独立判断会话和智能体是否可用。
- [确定官方摘要中间件的接入方式](tickets/003-official-summarization.resolution.md) · 主图与子图都装配同一类中间件，按最近 20 条消息保留原文，摘要有效且请求缩小时记录压缩成功。对话模型使用更新后的图消息，checkpoint 沿用图的默认保存方式。
- [固定子智能体独立压缩并恢复委派](subagent-auto-compaction-design.md) · 每次委派独立保存摘要，子图不写压缩事件。审批恢复使用当前配置，已有摘要仍可用。
- [手动压缩的命令与运行边界](thread-manual-compaction-design.md) · 2026-12-22 更新。手输或按钮代发 `/compact` 共用普通发送流程。仅前端拦截重复压缩，后端每次接收命令都创建独立 Run。正式聊天与智能体测试共用主图，执行入口通过 `AgentRunContext.command` 传递命令，摘要中间件在 `abefore_agent()` 提前结束。业务历史保留命令，图消息从一开始就不含命令。

## Not yet specified

首版开发前需要确认的决策均已记录。地图关闭表示规划完成，开发进度以本地开发票为准。

## Out of scope

- 升级前遗留的待审批运行不做专门迁移。
- 全量依赖升级、MCP 迁移、模型路由改造、跨进程协调和后台任务队列。
- 单个工具结果的全局截断策略，以及单独手动压缩固定子智能体的上下文。
