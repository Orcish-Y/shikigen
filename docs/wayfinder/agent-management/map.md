---
id: agent-management
title: 智能体管理与会话接入决策地图
labels: ["wayfinder:map"]
status: closed
assignee: codex
---

# 智能体管理与会话接入决策地图

本文记录开发前决策。首版的完成范围和实际行为见[开发指南](README.md)与[12 张实施票](implementation/index.md)。

## Destination

结合主流项目调查与本项目现状，形成经过用户逐项确认的智能体首版功能、配置和会话接入规则；功能确认后给出建议布局及可交给 Stitch 的设计输入。
终点是开发前的功能与交互规格，本地图不实施产品代码。UI 设计稿的当前交接状态见[确认智能体页面布局与 Stitch 设计输入](tickets/005-layout-stitch-handoff.resolution.md)。

## Notes

- 2026-10-31 用户调用 wayfinder，起点是[智能体与工作流调查](../../research/agent-and-workflow-orchestration.md)。旧报告是调查线索，其中缺少直接证据的陈述需重新核实，不能直接作为已确认功能。
- 用户明确提出：在“新会话”右侧增加下拉菜单，选择智能体创建会话；智能体页面支持设置默认会话智能体，以及启用／停用。生效边界的确认结果见 Decisions so far。
- 建图时用户已确认：当前聊天 Agent 纳入管理，作为首个内置智能体，通用配置集中到智能体页面；先完成“可复用配置 → 选择智能体创建会话 → 日常运行”闭环，再选择扩展。首版范围及内置保护的后续确认见 Decisions so far。
- 功能先确认，布局后讨论，之后由用户使用 Stitch。不得把建议、原报告示例或 UI 设计稿中的控件当作范围确认。
- 用户提前提出的两栏与贴边测试入口已通过布局票据细化并确认；早期[布局与测试讨论](layout-discussion.md)仅保留为过程资产。
- 决策使用 grilling 与 domain-modeling，调查使用 research，布局讨论使用 prototype。领域语言沿用 [GLOSSARY.md](../../../GLOSSARY.md) 与[领域文档约定](../../agents/domain.md)。
- 视觉沿用 [frontend/design.md](../../../frontend/design.md)；后续实现须遵循 AGENTS.md 的 StyleX 约定。当前只做调查与规划，不运行项目回归。
- 用户禁止擅自操作 Git；本 effort 的研究资产直接保存于工作区，不创建、切换、提交或推送研究分支。此处优先遵循用户指令，而非 wayfinder 的通用分支流程。
- [本地 tracker](tracker.md) 定义认领、依赖和结案方式。建图阶段只允许关闭 research 票据；非研究票据依赖用户实际参与，单次最多解决一项。
- 2026-11-01 六张票据全部结案，本地图已达到开发前规格的终点，[Stitch 设计输入](stitch-design-brief.md)已准备；后续 UI 稿件状态见下方更新。
- 2026-11-01 用户纠正浏览态理解，布局票据与 Stitch 输入已同步：浏览时左列表／右只读预览，默认置顶并在进入模块时选中，编辑时隐藏列表。参考用户指定的两份 HTML，正文仍统一保存在布局决议。
- 2026-11-03 用户修订工作目录展示要求，已更新[配置决议](tickets/003-agent-configuration.resolution.md)，并同步布局与 Stitch 输入；地图保持结案。
- 2026-11-03 用户确认 UI 设计已就绪，并指定预览、编辑、测试三份调整版 HTML；当前设计交接资产与后续边界统一记录在[确认智能体页面布局与 Stitch 设计输入](tickets/005-layout-stitch-handoff.resolution.md)。
- 2026-11-03 用户调用 to-spec，已将已确认决议与就绪 UI 稿整理为[智能体管理与会话接入首版规格](../../archive/2026-12-09/agent-management/PRD.md)，发布到本地 tracker，状态为 ready-for-agent；本地图继续保持结案。

## Decisions so far

2026-11-04 预览字段确认：统一使用 `model_name`，预览响应返回解析后的模型名称；移除额外的 `effective_model` 字段，配置中的空值继承语义保留。

2026-11-04 初始化职责补充：配置初始化统一由用户后续实现，智能体存储只读和校验，不在读取／启动时自动生成或写回配置。当前 `config.json` 已按用户要求显式补入内置助手与默认 ID；相关实现及测试按“预先提供配置”的边界调整。

同日启动职责确认：`AgentService` 只接收依赖、提供业务读取，不再单独初始化；已有配置校验、历史归属补齐及工具清理统一由 `Runtime.prepare_startup()` 执行。同步构造不执行异步存储操作，日常查询不承担这些启动写入。

2026-11-04 后续确认：智能体配置与默认指定统一存入 `config.json.agent_library`，SQLite 仅保存会话的稳定 `agent_id`；使用 `is_deleted` 软删除并保留原配置与身份，普通入口过滤，历史仍显示名称与删除标记，已删除项不能继续执行。当前处于开发期，不增加 SQLite 智能体配置迁出兼容逻辑。已同步[规格](../../archive/2026-12-09/agent-management/PRD.md)及第 01／02／04／08 开发票；完整删除与活动任务协调仍在第 08 票，本地图保持结案。

<!-- 只索引已关闭票据；建图范围确认记在 Notes。 -->

- [调查智能体主要能力与本项目缺口](tickets/001-capability-research.md)：五个样本已核验，当前单 Agent 的配置与会话绑定缺口已明确；功能候选及待用户确认的生效规则已整理。
- [确认智能体首版功能与能力边界](tickets/002-first-release-scope.md)：用户确认八组首版功能、草稿测试不自动保存及内置智能体删除保护，确定后续配置、会话与布局决策的范围。
- [调查智能体测试上下文与配置修改的生效规则](tickets/006-test-context-research.md)：构建测试支持多轮上下文，配置更新与清空历史是独立规则；不同产品与模式的差异已核实，供配置决策选择。
- [确认智能体配置与能力引用规则](tickets/003-agent-configuration.md)：字段与能力归属、空指令、子任务约束、保存校验和临时测试生命周期已确认；测试采用私有内存 SQLite＋内存 checkpoint。
- [确认默认智能体、会话绑定与启停行为](tickets/004-conversation-lifecycle.md)：会话归属、默认失效、启停、删除与旧会话接入已确认；新运行和审批继续读取最新已保存配置，不保留旧配置用于恢复。
- [确认智能体页面布局与 Stitch 设计输入](tickets/005-layout-stitch-handoff.md)：浏览／编辑布局、测试抽屉与日常聊天组件复用、保存／离开保护已确认；三份调整版 UI 设计稿已由用户确认就绪。

## Not yet specified

- 无。本地图范围内决策已完成。

## Out of scope

- 本轮产品代码、数据库或配置迁移的实际执行、测试验收、Git 操作、部署和安装包分发。
- 完整工作流画布与工作流执行引擎；仅在智能体边界中记录未来复用关系。
- 本首版新增技能、长期记忆、上下文压缩、知识库、自定义子智能体委派、任务调度平台、工作流复用、导入导出与配置版本：依[首版范围决议](tickets/002-first-release-scope.md)延后，今后另立范围。既有能力的保留与配置归属仍在本地图内讨论。
- 产品界面代码适配、实机验收与额外设计评审另行推进；本地图记录用户确认的 UI 设计稿就绪状态。
- 用户未授权的 AGENTS.md 修改、工作区协作规则修改。

