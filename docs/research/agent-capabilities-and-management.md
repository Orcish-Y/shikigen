# 智能体主要能力与管理功能调查

> 调查日期：2026-10-31。用途：智能体管理与会话接入的功能讨论输入。  
> 方法：联网核验第一方仓库与官方文档；当前分支文档可能继续变化，本文不是对固定 commit 的实现审计。  
> 范围：deer-flow、DeepSeek Harness、OpenClaw、Hermes，补充 Dify 管理产品。只做研究，不实施代码、操作 Git 或运行测试。  
> 本地代码事实另见[项目现状](../wayfinder/agent-management/baseline.md)；本文不重复代码审计。

## 1. 结论与证据边界

可复用智能体最值得先讨论的是：**身份与指令、模型、可用工具、管理状态，以及选用它创建会话后的配置生效规则**。这些足以构成首版闭环；技能、长期记忆、子智能体、定时任务有明确参考价值，但它们各自需要新的生命周期规则，不能从“智能体管理”四个字自动推导为本轮范围。这是结合样本的产品建议，尚非用户确认。

用户已经确认的方向是：将当前聊天 Agent 纳入管理，作为首个内置智能体并集中通用配置；先完成管理与会话闭环，再选择扩展。用户明确提出新会话右侧选择智能体、设置默认智能体、启用／停用。内置智能体的编辑保护、默认失效和停用影响等细节仍需确认。

调查还说明，**多个可选择的智能体配置**和**一次任务里多个智能体协作**是两项不同功能。例如 OpenClaw 将多个 Agent 组织为不同工作区与会话存储的路由目标；子智能体另有专门机制。首版管理多个配置并不要求同步交付协作调度器。[OpenClaw 多智能体路由](https://docs.openclaw.ai/concepts/multi-agent)、[子智能体](https://docs.openclaw.ai/tools/subagents)

## 2. 对原调查的必要纠偏

| 原报告表述 | 本次核验 | 可采用的表述及边界 |
|---|---|---|
| DeepSeek Harness 强调评估管道与自主 Loop 解耦 | 仓库确实存在；官方 README 与架构文档采用另一套核心描述 | 当前是基于 Cordis 的 everything-is-a-plugin 架构，模型适配器、工具、Session 日志和 Agent Loop 都可由插件组合。原报告“确定性评估 Pipeline”作为其主架构的判断没有获得直接支持，不应继续引用。[README](https://github.com/deepseek-ai/deepseek-harness/blob/master/README.md)、[架构](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.md) |
| OpenClaw 是 DAG 任务树 + 专家调度平台 | 官方核心文档描述 Gateway、多 Agent 路由、工作区与状态隔离 | 不能据此称为 DAG 工作流平台。其团队预设还明确区分委派提示与调度器；旧报告的 DAG 定性没有获得支持。本次没有证明整个生态不存在其他工作流扩展。[多智能体路由](https://docs.openclaw.ai/concepts/multi-agent) |
| deer-flow 主要是代码级 Graph 抽象 | 当前官方资料已有 Harness 与 App 分层以及 Custom Agent 配置和会话绑定 | 不宜用 LangGraph 的通用图概念代替 deer-flow 当前产品能力。其 Custom Agent 可携带模型、工具组、技能、允许的子智能体、记忆开关和 SOUL；会话可以绑定默认 Lead 或 Custom Agent。[官方介绍](https://github.com/bytedance/deer-flow/blob/main/frontend/src/content/en/index.mdx)、[API](https://github.com/bytedance/deer-flow/blob/main/backend/docs/API.md) |
| Hermes 只有函数调用循环，上层生命周期依赖外部系统 | 官方已提供独立 profiles、持久记忆与 standing goals 等产品能力 | “支持函数调用循环”不足以概括当前 Hermes；profiles、会话恢复和持续目标更适合作管理产品参考。[Profiles](https://hermes-agent.nousresearch.com/docs/user-guide/profiles)、[持续目标](https://hermes-agent.nousresearch.com/docs/user-guide/features/goals) |
| Dify Agent 是工作室内的一种传统应用 | 官方目前同时保留旧 Agent app 和新的 Agent beta 文档 | 本文凡引用新 Agent 均注明 beta。其 overview 标注最后修改于 2026-10-29；不能把这套较新能力当作所有 Dify 部署已有的稳定标准。[新 Agent 概览](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/overview)、[旧 Agent app](https://docs.dify.ai/en/cloud/use-dify/build/agent) |

## 3. 五个样本提供什么直接证据

| 样本 | 已核验的直接事实 | 对本次讨论的意义／限制 |
|---|---|---|
| deer-flow | Custom Agent 的导出包包含名称、描述、模型、工具组、技能、允许的子智能体、记忆开关和 SOUL；排除会话、记忆内容和凭据。Thread 创建可带 `assistant_id`。[API](https://github.com/bytedance/deer-flow/blob/main/backend/docs/API.md) | 可以复用配置而不复制会话和秘密。不能把其子智能体管理的启停直接当作普通 Custom Agent 的启停语义。 |
| DeepSeek Harness | 声明式 Agent presets 组合工具、提示词区段与技能；支持多个组合。用户默认供新 Session 使用；存活 Agent 保留其已用的组合修订，重启恢复使用当前定义，缺失定义会拒绝恢复。[Preset Registry](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/preset/agent-preset-registry/README.md) | “修改配置影响哪里”需要明确规则。该项目的 preset 是插件组合，不能直接等同于 Shikigen 的简单表单或安全边界。 |
| OpenClaw | 一个 Agent 有自己的 workspace、配置／状态位置和 Session store；消息经 bindings 路由。工作目录并非硬沙箱；技能可配置默认与单 Agent 白名单。[多智能体路由](https://docs.openclaw.ai/concepts/multi-agent) | 配置、会话和执行环境有不同职责。渠道路由、鉴权和隔离是其宿主产品特征，不必整体搬入桌面聊天管理。 |
| Hermes | Profile 是独立的配置、SOUL、会话、记忆和状态目录；可切换 CLI 默认 profile。它和 `terminal.cwd`、沙箱是三个概念。[Profiles](https://hermes-agent.nousresearch.com/docs/user-guide/profiles) | 默认选择并不等于修改旧会话；配置档案也不自动提供文件访问隔离。其 CLI 默认的具体语义不是聊天按钮的既定规范。 |
| Dify 新 Agent beta | Agents 页面管理可复用能力；能力包含角色／指令、模型、技能、工具、文件，任务则是某次聊天消息或节点指令；可独立聊天，也可作为工作流一步。[概览](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/overview) | 管理页与任务入口可以分开，但本轮不需要据此建设工作流。beta、云文档和部署版本差异必须保留。 |

用于本项目讨论时，建议明确三类职责，具体生效规则再由用户选择：

- **智能体配置**：可重复使用的身份、指令和能力默认值，以及启用状态。
- **会话**：选用的智能体、聊天历史及允许存在的会话覆盖；它不能只依赖当前全局默认来判断自己属于谁。
- **运行**：这次执行实际采用的配置、执行状态、错误、工具活动和用量；取消运行与停用配置是两个动作。

这是从上述样本提炼的讨论模型，不是五个产品共有的数据库结构，也不预先规定快照还是读取最新配置。

## 4. 功能候选表：先构成管理与会话闭环

以下“建议”只用于后续确认；它们不是规格，也不表示项目已经支持。

| 能力 | 官方参考事实 | 本项目的首版候选／需要确认 |
|---|---|---|
| 身份与用途 | Dify 新 Agent beta 创建时可设置名称、角色和描述；deer-flow 有显示名和标识名。[Dify 构建](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/build)、[deer-flow README](https://github.com/bytedance/deer-flow) | 建议名称、描述、稳定标识；头像可选。用户看到的名字与持久引用标识应区分。 |
| 系统指令／行为设定 | Hermes 使用 SOUL；deer-flow 有 SOUL 与框架提示扩展。deer-flow 明确提示扩展不改变工具授权或运行限制。[Hermes Profiles](https://hermes-agent.nousresearch.com/docs/user-guide/profiles)、[deer-flow 配置](https://github.com/bytedance/deer-flow/blob/main/backend/docs/CONFIGURATION.md) | 建议支持智能体专属指令；需要确认是附加指令还是替换当前指令，以及内置框架指令是否可见、可改。不能把提示文字当作执行权限。 |
| 模型与推理 | Dify 新 Agent beta 可选模型；deer-flow 模型 API 报告推理能力；DeepSeek Harness 在 Session 步骤中读取模型选择。[Dify 构建](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/build)、[deer-flow API](https://github.com/bytedance/deer-flow/blob/main/backend/docs/API.md)、[DeepSeek 架构](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/architecture.md) | 建议选择已有模型配置并按其支持能力显示参数。需确认聊天是否允许临时覆盖、覆盖持续多久；不要默认每个模型都有 temperature、top-p 或相同推理档位。 |
| 工具与 MCP | deer-flow 支持工具组；Dify 新 Agent beta 可添加插件、API、工作流、MCP 工具。[deer-flow API](https://github.com/bytedance/deer-flow/blob/main/backend/docs/API.md)、[Dify 构建](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/build) | 建议引用现有工具／连接配置并选择可用范围。工具注册、凭据配置与智能体允许使用哪些工具属于不同操作；需明确空选择、工具失效和连接停用的表现。 |
| 运行边界 | DeepSeek Harness 将沙箱模式与审批策略视为两个独立执行参数；Hermes 支持危险命令审批及无人值守策略。[权限预设](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/permission-presets.md)、[Hermes 安全](https://hermes-agent.nousresearch.com/docs/user-guide/security) | 建议先把已有运行上限等通用配置集中管理；审批体系若未实现，不应先出现一个没有执行保障的 HITL 开关。需确认轮数、超时等现有设置的归属。 |
| 新建、编辑、复制与删除 | Hermes profiles 与 Dify 新 Agent beta 均提供创建与复用路径；Hermes 复制时明确处理配置和历史差异。[Profiles](https://hermes-agent.nousresearch.com/docs/user-guide/profiles)、[Dify 构建](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/build) | 建议先讨论新建、编辑和复制；删除是否首版交付，以及关联会话如何保留，需要单独确认。复制配置不应默认为复制历史、记忆或凭据。 |
| 当前 Agent 纳入管理 | 这是用户已确认的本项目方向；外部样本不决定内置保护规则 | 首个内置智能体承接现有通用配置。待确认可编辑字段、是否允许停用／删除，以及迁移旧会话时显示什么身份。 |
| 默认智能体 | DeepSeek Harness 的用户默认用于新 Session；Hermes sticky profile 默认用于后续无显式目标的命令。[Preset Registry](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/preset/agent-preset-registry/README.md)、[Profiles](https://hermes-agent.nousresearch.com/docs/user-guide/profiles) | 用户已要求。建议普通“新会话”使用默认，右侧下拉显式选择；默认变更是否仅影响新会话、默认无效时阻止还是回退，都待确认。 |
| 启用／停用 | 本轮未发现五个样本对“停用聊天智能体后，旧会话与进行中运行怎么办”具有统一语义 | 用户已要求。需分别确认能否创建新会话、能否在旧会话继续、是否影响正在执行的 Run；不能把“停用配置”直接实现为“取消运行”。 |
| 调试与运行观察 | Dify 新 Agent beta 可在构建聊天中试用；其会话集中在 Logs 中并带来源标记。[构建](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/build)、[概览](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/overview) | 建议首版至少有“用此智能体开始对话”并观察已有工具结果和错误。独立调试面板、草稿试跑及日志筛选可另选；不能要求展示供应商未公开的内部推理。 |

## 5. 扩展能力：有价值，但先选择再细化

| 扩展 | 可核验事实 | 建议取舍 |
|---|---|---|
| 技能 | Hermes 将技能定义为按需加载的知识文档；deer-flow 可按 Agent 过滤发现与激活范围。[Hermes Skills](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills)、[deer-flow 配置](https://github.com/bytedance/deer-flow/blob/main/backend/docs/CONFIGURATION.md) | 优先考虑“给智能体关联已有技能”；技能编辑器、市场、自动生成不必绑定首版。技能程序指导与工具执行权限应分别表达。 |
| 长期记忆 | Hermes 的跨会话记忆是有界持久文件，在 Session 开始时注入快照；新写入不会立即替换当前提示快照。[Persistent Memory](https://hermes-agent.nousresearch.com/docs/user-guide/features/memory) | 需要先决定记忆属于用户、智能体还是项目，以及读取、修改、清除和共享规则。会话历史持久化不等于已经拥有长期记忆。 |
| 上下文压缩与恢复 | deer-flow 将上下文管理纳入 Harness；Hermes 会话恢复会结合当前 profile 配置与保留的 Session 设置。[deer-flow 核心概念](https://github.com/bytedance/deer-flow/blob/main/frontend/src/content/en/introduction/core-concepts.mdx)、[Hermes Sessions](https://hermes-agent.nousresearch.com/docs/user-guide/sessions) | 可先沿用现有 Runtime，是否让每个智能体单独调整压缩策略再议。配置变更与恢复行为应被描述，不能承诺完全复现外部副作用。 |
| 工作目录与环境 | OpenClaw 和 Hermes 均明确工作目录不是访问隔离。[OpenClaw 多智能体](https://docs.openclaw.ai/concepts/multi-agent)、[Hermes Profiles](https://hermes-agent.nousresearch.com/docs/user-guide/profiles) | 如桌面任务确实依赖本地文件，考虑默认工作目录；项目／会话覆盖与沙箱边界另议。凭据仍应由独立配置管理。 |
| 知识库／参考文件 | Dify 新 Agent beta 区分可阅读文件、任务流程技能和 Agent Knowledge Base。[构建](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/build) | 有材料检索需求再纳入；不把“长期记忆、技能、附件、RAG”塞进一个含糊的知识开关。 |
| 子智能体委派 | deer-flow 可配置允许的子智能体目录；OpenClaw 有单独子智能体机制。[deer-flow README](https://github.com/bytedance/deer-flow)、[OpenClaw 子智能体](https://docs.openclaw.ai/tools/subagents) | 管理页可为未来保留关系，但首版不必承诺团队调度。委派目标、并发、权限、结果与会话保留需要后续独立决策。 |
| 长期目标与定时执行 | Hermes standing goal 会在未完成时续跑并以 continuation turn 预算限制；OpenClaw 把 cron、webhook 等作为 Gateway 自动化。[Hermes Goals](https://hermes-agent.nousresearch.com/docs/user-guide/features/goals)、[OpenClaw Automations](https://docs.openclaw.ai/automation/cron-jobs) | 持续目标、定时任务与普通聊天不是同一种生命周期。先确保可停止、可恢复及费用／轮数边界，再选择扩展；不必为首版管理页建设调度中心。 |
| 导入导出／版本 | deer-flow 可导入导出配置但排除会话、记忆内容和秘密；Dify 新 Agent beta 支持导入和版本回看。[deer-flow API](https://github.com/bytedance/deer-flow/blob/main/backend/docs/API.md)、[Dify 概览](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/overview) | 可在多配置需求明确后建设。首版即便没有完整版本 UI，仍须确定编辑对现有会话、恢复和运行的影响。 |

## 6. 功能确认时必须回答的少量问题

以下是本次研究提出的决策点，不代替用户回答：

1. **配置字段**：首版是否包含名称／描述、专属指令、模型、工具选择、已有执行上限；技能、工作目录和长期记忆哪些需要立即加入？
2. **配置生效**：修改后仅用于新会话，旧会话下次发送读取最新配置，还是由用户显式更新？DeepSeek 与 Hermes 的行为已经说明不存在唯一行业答案。
3. **会话归属**：创建后是否固定智能体；若允许更换，历史上下文、工具范围和显示身份如何解释？
4. **默认与停用**：默认是否只能是启用的智能体；停用默认时如何处理；对旧会话和活动运行分别产生什么影响？
5. **内置智能体与历史会话**：哪些属性受保护；现有会话如何关联首个内置智能体；是否允许删除任何仍被会话引用的配置？
6. **试用入口**：首版复用普通聊天即可，还是需要不污染正式会话的临时调试；保存前能否试跑草稿？

建议先用这些问题收敛功能，再生成布局与 Stitch 输入。新 Agent beta 的布局、旧报告的双栏示意和本文候选项，都不能自动视为已确认的页面规格。

## 7. 尚未核实与未纳入的内容

- 没有得到直接证据支持原报告的 OpenClaw DAG 主架构和 DeepSeek 评估 Pipeline 主架构；已在上文纠偏，不把“没找到支持”扩大为“代码绝无这种能力”。
- 没有核验每个项目的每个运行路径、平台差异或版本兼容性；本文只采用足以支持功能候选的官方表述。
- 未确认五个样本具有统一的普通聊天 Agent 启停／删除／默认失效规则；本项目应主动定义，而非凭截图类推。
- Dify 新 Agent 属 beta；旧 Agent app 和新 Agent 的能力不可混写，云文档也不能证明当前自部署版本已经全部可用。
- 本文不把本地已有 Runtime、工具库等事实标记为“管理页已实现”；代码能力与产品入口的差距由独立 baseline 记录。
