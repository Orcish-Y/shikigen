# 智能体功能讨论入口

> 更新于 2026-11-01。首版范围以[范围决议](tickets/002-first-release-scope.resolution.md)为准，具体配置与临时测试规则以[配置决议](tickets/003-agent-configuration.resolution.md)为准，日常会话规则见[会话生命周期决议](tickets/004-conversation-lifecycle.resolution.md)，布局见[布局决议](tickets/005-layout-stitch-handoff.resolution.md)；本文件保留原候选文件路径，作为导航，不是独立规格。

## 已完成的规格确认

[确认智能体首版功能与能力边界](tickets/002-first-release-scope.md)已结案。八组功能的具体结果、三项确认的边界及后续核对场景均记录在[决议正文](tickets/002-first-release-scope.resolution.md)，不再把草稿测试和内置保护列为未回答问题。

[确认智能体配置与能力引用规则](tickets/003-agent-configuration.md)已结案，字段归属、空指令、能力引用、保存与临时测试规则统一见其决议。

[确认默认智能体、会话绑定与启停行为](tickets/004-conversation-lifecycle.md)已结案，会话归属、默认、启停、删除、旧会话与配置生效规则统一见其决议。

[确认智能体页面布局与 Stitch 设计输入](tickets/005-layout-stitch-handoff.md)已结案，并已按用户纠正更新列表与只读预览、默认置顶及进入选中、编辑态隐藏列表；双栏、测试抽屉、响应式与未保存离开保护统一见布局决议。

## 设计交接

本地图六张票据均已结案。[Stitch 设计输入](stitch-design-brief.md)包含可粘贴的主提示词和补充状态提示词；接下来由用户生成 UI，再评价实际设计稿，未进入产品代码实施。

## 延后能力的调查入口

本首版暂不新增的扩展见[范围决议](tickets/002-first-release-scope.resolution.md)。后续另立范围时，可从[官方调查](../../research/agent-capabilities-and-management.md)继续评估：技能需真实加载规则，长期记忆需归属与读写清理规则，知识库需导入检索能力，自定义委派需权限和父子生命周期，自动任务需触发与结果交付规则。

单会话 checkpoint 不等于长期记忆；固定 task 不等于用户创建智能体之间的委派；保留已有 Goal 能力也不等于建设任务调度平台。

## 依据与布局讨论

- [现有能力基线](baseline.md)：当前代码已具备的基础与接入缺口。
- [智能体主要能力与管理功能调查](../../research/agent-capabilities-and-management.md)：五个样本的一手证据及调查边界。
- [布局与测试讨论](layout-discussion.md)、[文字原型](layout-prototype.md)：早期讨论过程资产，最终采用结果以布局决议为准。

