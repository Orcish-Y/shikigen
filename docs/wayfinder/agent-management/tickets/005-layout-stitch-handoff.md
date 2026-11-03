---
id: agent-layout-stitch-handoff
title: 确认智能体页面布局与 Stitch 设计输入
parent: agent-management
labels: ["wayfinder:prototype"]
mode: HITL
status: closed
assignee: codex
blocked_by: [agent-configuration, agent-conversation-lifecycle]
resolution: 005-layout-stitch-handoff.resolution.md
---

# 确认智能体页面布局与 Stitch 设计输入

## Question

在功能和行为确认后，怎样组织智能体列表与只读预览、编辑配置、启停与默认操作、调试入口，以及会话选择菜单？建议布局如何沿用现有应用外壳并适配窄屏？有哪些必须让 Stitch 画出的状态和交互？

已确认配置规则如何转为可选系统指令的空状态、失效工具、保存失败／结果待核实及测试停止清理中的反馈？未保存配置草稿的离开保护如何交互？结束测试不等同于自动保存或丢弃配置草稿。

使用 prototype 提供低成本布局草案供用户反馈；本阶段可用文字或线框，不写正式前端代码。确认后整理 Stitch 设计输入，设计稿的当前交接状态见本票决议。

## 用户输入与讨论资产

- 2026-11-01 使用 prototype 整理[文字原型](../layout-prototype.md)，包含目录、双栏编辑、测试抽屉、尺寸估算、保存／离开反馈与 Stitch 画面清单。用户对本轮 Q1–Q5 回复“全部同意”，已结案。
- 随后用户明确纠正：浏览态与其他页面外壳一致，左侧智能体列表、右侧预览；默认智能体置顶，进入模块时选中默认；编辑时隐藏列表。参考[智能体预览](../../../../design/demo-智能体预览.html)与[智能体编辑](../../../../design/demo-智能体编辑.html)，已更新同一决议与交接输入，取代原“独立列表页、点击即编辑”的理解。
- 2026-11-03 用户要求将测试聊天复用日常对话组件与交互的方向补入记录；具体复用范围、适配与独立状态边界已写入[布局与交接决议](005-layout-stitch-handoff.resolution.md)，并同步 Stitch 输入。
- 2026-11-03 用户明确 UI 设计已就绪，并提供预览、编辑、测试三份调整版 HTML；文件入口与就绪记录见[布局与交接决议](005-layout-stitch-handoff.resolution.md)。
- 用户提出顶部名称／图标／说明，下方左系统指令、右智能体配置；测试入口改为右侧贴边悬浮按钮，点击从右侧展开可收起抽屉。详见[布局与测试讨论](../layout-discussion.md)。这是提前提供的布局输入，不解除功能与生效规则的依赖，也不代表整体布局已定稿。
- [配置决议](003-agent-configuration.resolution.md)与[会话生命周期决议](004-conversation-lifecycle.resolution.md)作为布局前置依据；本票据的最终确认见下方决议。

## 决议

[布局与交接决议](005-layout-stitch-handoff.resolution.md)是本票唯一决策正文，记录用户已确认的列表与预览、默认置顶与选中、隐藏列表后的双栏编辑／响应式、覆盖测试抽屉、启停／默认提交时机及未保存离开保护，并索引已就绪的三份调整版 UI 稿。[Stitch 设计输入](../stitch-design-brief.md)保留为设计输入沿革；后续代码实现与产品验收另行推进。

