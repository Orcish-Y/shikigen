# 子智能体的工具来源与权限上限

> 调查日期：2026-11-16。问题：子智能体能否拥有父智能体没有直接暴露的工具；是否必须对父 `tools` 求交集。
> 方法：重新联网读取第一方文档及源码；DeepSeek、Hermes、deer-flow三个仓库通过 GitHub 官方页面的 `currentOid` 固定，关键实现再读取同一 SHA 的 raw 文件。GitHub API 公共请求被限流，搜索引擎的 commits 页面有旧缓存，未用它们替代版本核对。其余四项依据调查当日的官方滚动文档，不将其视作所有历史版本的行为。
> 范围：工具装配、普通委派与可选配置、执行权限；不审计所有插件、外部代理后端或操作系统隔离实现。没有运行产品测试。本文提供事实与设计输入，不把任何样本写成本项目必须遵循的规则。

## 读法与核心区别

需要分别讨论三个集合：**父模型当前直接拿到的工具**、**宿主允许配置给委派目标的工具目录**、**执行时真正获准进行的操作**。从子工具不继承父工具列表，不能推出子调用不受审批、凭据、用户权限或沙箱限制；反过来，继承父工具组也不能直接证明子最终 `tools[]` 一定是父最终 `tools[]` 的子集。下面按实际装配层级描述。

| 样本与固定版本 | 默认普通委派 | 可选配置与父交集结论 |
|---|---|---|
| [DeepSeek Harness `39163dd`](https://github.com/deepseek-ai/deepseek-harness/tree/39163dd30f703a79079e2d2446545cff3c453738) | 本地 spawn 省略 `agentPreset` 时加入父当前 preset revision；fork 同样继承 composition | spawn 可选择独立 preset，其插件提供工具；父 Agent 局部工具限制不导入。**不存在所有本地子 Agent 都必须和父最终工具列表求交集的统一规则。**见下文源码。 |
| [Hermes `b9cb7a2`](https://github.com/NousResearch/hermes-agent/tree/b9cb7a243a0a76bf76287b75a1065fe1e851e391) | 公开 `delegate_task` 不接受 `toolsets`；普通 spawn 继承父 enabled toolsets 和 disabled toolsets，再施加子禁用项 | 内部工具组解析明确执行父范围过滤；常规业务工具不能由模型在委派时任意扩张。宿主允许多层时，`delegation` 是按深度授予的控制工具例外；不宜表述为“每个最终工具名称在任何模式下都必须在父列表”。 |
| [deer-flow `75443ec`](https://github.com/bytedance/deer-flow/tree/75443ecc23307c7e1e1a69f9e0f0ac353f500410) | 普通 `task` 按父 `tool_groups` / MCP 选择重新装配，再应用子 `tools` 白名单及 denylist | 子 `tools` 名称配置只能缩小候选列表，不能凭名称注册新实现。但**源码不是对子和父最终 `tools[]` 求交集**；模型条件工具和中间件工具需要另看。 |
| [LangChain官方专家示例](https://docs.langchain.com/oss/python/langchain/multi-agent/subagents-personal-assistant#4-create-the-supervisor-agent) | 主智能体只获得委派包装工具，专家装配自己的业务工具 | 明确不要求主挂载底层日历／邮件工具，子工具需要审批时在子Agent安装HITL。 |
| [Deep Agents](https://docs.langchain.com/oss/python/deepagents/subagents#subagent-dictionary-based) | `tools` 未指定时继承父工具 | 显式指定时替代继承列表，可配置专用工具；复杂目标可传已编译图。 |
| [Claude Code](https://code.claude.com/docs/en/sub-agents#scope-mcp-servers-to-a-subagent) | 可以继承工具，也可显式限制子工具 | 支持只给子智能体配置MCP，主对话不获得这些工具；管理限制及权限规则仍适用。 |
| [OpenClaw](https://docs.openclaw.ai/tools/subagents/tool-policy#delegate-tools-to-a-coding-agent) | 默认保留调用者工具上限 | 操作者可向指定编码目标授予受限例外，放开调用者自身的deny层；全局及其他限制不因此放开。 |

## DeepSeek Harness：可独立选择 composition，执行权限另行继承

### 父直接工具与子工具来源

父直接工具来自它所用的 preset 插件和可见的宿主注册；没有一个适用于全部部署的固定工具列表。以 Web 默认 `standard` 为具体样本，声明包括 Bash / PowerShell（按平台二选一）、文件操作与搜索、jobs、schedule、skills、goal、规划、`subagent`、`subagent_fork`、workflow、用户问答、todo、web、文件展示、Office，以及有条件启用的插件管理。默认 delegation 行没有配置独立 `agentPreset`。这是插件声明目录，不代表条件工具在每次模型请求中都已启用。[固定 `standard.patch.yml`，L21–50、L89–137](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/bundle/web-app/presets/standard.patch.yml#L21)

本地 spawn 的官方说明明确：省略 preset 时加入父当前 revision；显式 `agentPreset` 则独立选择当前注册的 preset。子注册 scope 位于继承或独立选择的 preset 下，父 Agent 局部工具限制不导入。关键源码 `applyChildComposition()` 在有选择时调用 `presets.mount(childCtx, id)`，否则调用 `composeFrom(childCtx, parent.ctx)`；新的子配置不从父 `tools` 列表复制白名单。[spawn README，L56、L84](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/subagent/subagent-spawn-in-process/README.md#L56)、[`applyChildComposition`，L190–221](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/subagent/subagent/src/child-agent.ts#L190)

### 是否可以额外自定义工具；默认与可选模式

**可以通过宿主预先声明的独立 preset 配置不同工具插件**，因此子可拥有父当前 preset 没有的工具。这不是让模型提交任意代码或无限工具名：`tool-subagent` 的 `agentPreset` 是宿主默认值；只有配置了 `allowedAgentPresets`，模型才看到 `agent_preset` 枚举并能在白名单中选择。只有 in-process spawn 支持该选择；fork 和外部 backend 拒绝这个选项。当前工具配置中的旧 `persona` / `toolFilter` 会触发迁移错误，persona 和工具应进入 preset composition；历史描述符的恢复兼容仍保留旧限制。[`tool-subagent` README，L39–61](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/subagent/tool-subagent/README.md#L39)

当前核对版本的 Web 标准入口叫 `subagent` / `subagent_fork`，不能把其他时期的“scripting 子代理”工具过滤叙述当作当前全部模式的规则。独立 preset 能力也不能反推默认 spawn 已经独立：默认仍是继承 composition。[固定默认声明，L99–110](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/bundle/web-app/presets/standard.patch.yml#L99)

### 审批、沙箱及更高层上限

工具 composition 与执行权限采用不同机制。`captureDelegatedPolicyOverrides()` 在委派边界捕获父 Session 的显式 sandbox override，并在审批能力已装配时把子 `approvalPolicy` 固定为 `never`；`appendDelegatedPolicyOverrides()` 写入子日志。这里 `never` 表示需要审批的请求自动拒绝，**并非自动批准**。父一次性授权和部署默认值不在该捕获字段里；没有 Session override 时仍按宿主执行器的默认策略解析。[`captureDelegatedPolicyOverrides` / `appendDelegatedPolicyOverrides`，L224–282](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/subagent/subagent/src/child-agent.ts#L224)、[`ApprovalPolicy`，L59–69](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/interaction/user-approval/src/index.ts#L59)、[sandbox 策略解析，L200–217](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/sandbox/sandbox-policy/src/index.ts#L200)

因此，“子比父多工具”与“子可以扩大文件／执行权限”不能画等号。还须保留信任边界：官方明确 preset **不是安全沙箱**，YAML 和插件可以执行 Host 代码；这套 composition 不防御恶意宿主插件。外部 ACP / Codex / Claude / DSH SDK backend 有自己的权限系统，本次没有把本地子策略推广到所有外部运行路径。[preset registry 的限制，L99](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/preset/agent-preset-registry/README.md#L99)、[外部 provider 权限边界，L119–123](https://github.com/deepseek-ai/deepseek-harness/blob/39163dd30f703a79079e2d2446545cff3c453738/packages/subagent/subagent/README.md#L119)

## Hermes：普通委派继承父 toolsets，角色工具有宿主授予例外

### 父直接工具与子工具来源

父工具由 `enabled_toolsets`、`disabled_toolsets`、注册表与可用性检查解析；`enabled_toolsets=None` 表示请求全部工具，disabled 在启用和组合展开后扣除。它仍不是一个恒定的 CLI 工具清单。[`get_tool_definitions`，L227–238](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/model_tools.py#L227)、[`_select_tool_names`，L335–357](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/model_tools.py#L335)

公开 `delegate_task` 签名没有 `toolsets` 参数，官方文档也明确模型不能逐次选择或扩大子 toolsets。正常 spawn 构造传入 `toolsets=None`，子构造器调用 `_resolve_child_toolsets()`，再把结果作为 `enabled_toolsets` / `disabled_toolsets` 交给新 `AIAgent`。[公开签名与普通 spawn，L518–524、L604–614](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/tools/delegate_tool.py#L518)、[子构造，L262、L315](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/tools/delegate_tool.py#L262)、[官方 Inherited Tool Access](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/website/docs/user-guide/features/delegation.md#inherited-tool-access)

### 显式父范围过滤与自定义工具限制

`_resolve_child_toolsets()` 的明确规则如下：父有 enabled 列表时用它；父为全部工具模式时，从 `valid_tool_names` 推导所属工具组；无可读父信息才回退 `terminal/file/web`。内部若收到显式工具组列表，先展开父组合工具组，再保留父范围内的请求；`_expand_parent_toolsets()` 用工具名称集合判断其他组是否为父组合的子集，避免仅按工具组名称交集误删 `hermes-cli` 已有的 `web` / `terminal`。没有显式列表就继承父 enabled；父 disabled 也传给子。[`_expand_parent_toolsets` / `_resolve_child_toolsets`，L38–123](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/tools/delegate_tool_toolsets.py#L38)

正常模型委派不能通过子配置添加父没有启用的业务工具组。内部缩小工具组时，`inherit_mcp_toolsets` 默认为 true，会补回父 MCP 工具组；它补的是父已有组，不是所有全局 MCP。leaf 还阻止 `delegate_task`、`clarify`、`memory`、`send_message`、`cronjob_manage`，并移除 kanban。[子工具解析，L13–23、L98–123](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/tools/delegate_tool_toolsets.py#L98)、[`_get_inherit_mcp_toolsets`，L228–230](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/tools/delegate_tool_config.py#L228)

**宿主授予的控制工具例外**：当前角色由深度和 `orchestrator_enabled` 推导，旧模型 `role` 参数不决定权限。默认 `max_spawn_depth=1` 是单层 leaf；宿主提高深度后，深度预算内的子成为 orchestrator。解析器会无条件重加 `delegation` 并移除 inherited disabled 中的同名项，源码特意说明它是 role-granted，而非 inherited。故 Hermes 支持“常规业务工具父范围上限”，却不是毫无例外的逐名称父交集定律。[角色推导，L247–262](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/tools/delegate_tool.py#L247)、[角色例外，L116–123](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/tools/delegate_tool_toolsets.py#L116)、[深度默认值说明，L204–226](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/tools/delegate_tool_config.py#L204)

### 审批、沙箱及未核实边界

子工具继承不取代执行审批。子 worker 的非交互危险命令回调默认 deny；`delegation.subagent_auto_approve` 是宿主 opt-in。Gateway 背景子有可用渠道时可把审批送回原聊天；没有能承接审批的渠道时明确拒绝。审批系统本身还有 `approvals.deny` 与 hardline 等优先于 YOLO 的规则；不能把“启用 terminal 工具组”解释为所有命令自动获准。[子回调，L37–61](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/tools/delegate_tool_config.py#L37)、[官方背景子审批说明](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/website/docs/user-guide/features/delegation.md#approvals-from-background-children)、[官方 Security](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/website/docs/user-guide/security.md#user-defined-deny-rules-approvalsdeny)

官方区分独立终端 session 与共享 terminal environment，并把 Docker / Modal 等容器隔离列为独立能力；不能从新 `AIAgent` 或新 terminal session 推导独立 OS 沙箱。此次只核对普通委派及内部解析，没有穷尽所有 profile 路由、插件动态注册和可用性检查变化，因此不宣称所有跨 profile 场景的**实际工具 schema 快照**都与父严格逐名称相交；可以确定的是上述父 toolsets 选择与 disabled 传播规则。[进程生命周期说明](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/website/docs/user-guide/features/delegation.md#background-process-lifetime)、[Security 概览](https://github.com/NousResearch/hermes-agent/blob/b9cb7a243a0a76bf76287b75a1065fe1e851e391/website/docs/user-guide/security.md#overview)

## deer-flow：继承父工具组装配，再施加子白名单

### 父直接工具与普通子工具装配

父工具由 `get_available_tools()` 合并配置工具、builtin、MCP、ACP 和插件工具；配置工具按 `groups` 过滤，部分 builtin 按运行能力或模型条件添加。因而这里也没有一个适用于所有 Lead / Custom Agent 的恒定工具列表。[`get_available_tools`，L148–184、L198–244、L308–344](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/tools/tools.py#L148)

普通 `task_tool` 从 metadata 读取父 `tool_groups`，向 `get_available_tools(groups=parent_tool_groups, model_name=effective_model, subagent_enabled=False)` 重新装配工具，存在父 `mcp_plugins` 选择时也传递它；同次运行的 extension snapshot 继续传入。它把新装配的工具交给 `SubagentExecutor`，**没有拿父最终 `tools[]` 求交集的步骤**。[`task_tool`，L1076–1118](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/tools/builtins/task_tool.py#L1076)

### 默认子类型与自定义工具

`general-purpose` 的 `tools=None` 保留上述候选工具，禁止 `task`、`ask_clarification`、`present_files`；`bash` 的白名单为 `bash/ls/read_file/write_file/str_replace`，仍受同一 denylist。它不是“只能使用 bash 一个工具”。[general-purpose 配置，L58–62](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/subagents/builtins/general_purpose.py#L58)、[bash 配置，L46–49](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/subagents/builtins/bash_agent.py#L46)

`config.yaml` 的 `custom_agents` 和管理员管理的子定义，都转为 `SubagentConfig.tools` / `disallowed_tools`。`_filter_tools()` 只在候选工具中按名称保留 allowed，再删除 disallowed；`[]` 得到空基础列表，白名单不能凭一个名称创建实现，也不能在这一步突破父工具组装配范围。[子定义解析，L29–55、L94–117](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/subagents/registry.py#L29)、[`_filter_tools`，L895–922](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/subagents/executor.py#L895)

但“严格父最终工具子集”仍过强。源码明确扩展中间件可以在基础过滤之后声明工具，并再施加子 allow/deny 与授权检查；工具装配还按**子所选模型**添加 vision 工具。**源码推论，未实机测试**：若已获准选择的子模型支持 vision、父模型不支持，且子白名单容许，则子 `view_image` 可在父本轮未暴露它时出现。这不等于 `custom_agents.tools` 能任意从全局目录添加新工具，只说明限制发生在工具组／子策略等层级，而不是完整父 schema 快照的逐名称交集。[模型条件，L240–244](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/tools/tools.py#L240)、[中间件工具与最终子策略检查，L1223–1303](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/subagents/executor.py#L1223)

### 审批、沙箱及更高层上限

子继续接收父运行中的用户、角色、authz attributes、MCP authority、sandbox state 等上下文；中间件声明工具使用与普通工具同一授权 provider / principal 决策。原生子没有可恢复 checkpoint，装配时调用已有 HITL builder 且 `supports_resume=False`，匹配到需要审批的调用采用 fail-closed 路径；禁用该配置时不产生该约束。这些是执行／授权机制，不能仅从子白名单推断。[上下文传播，L1115–1134](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/tools/builtins/task_tool.py#L1115)、[中间件授权与 HITL，L1223–1275](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/subagents/executor.py#L1223)

普通子组装使用 `subagent_enabled=False`，默认配置也禁用 `task`，因此这里讨论的是固定子类型单层路径。工具目录还会按宿主 `is_host_bash_allowed()` 排除 LocalSandboxProvider 下未获准的 host bash；子名叫 `bash` 或白名单列出 `bash` 都不会凭此恢复被装配层移除的实现。沙箱强度取决于实际 provider，不能从上下文隔离或独立事件循环推导 OS 隔离。[工具组过滤和 host bash gate，L105–130](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/tools/tools.py#L105)、[普通子装配参数，L1096–1110](https://github.com/bytedance/deer-flow/blob/75443ecc23307c7e1e1a69f9e0f0ac353f500410/backend/packages/harness/deerflow/tools/builtins/task_tool.py#L1096)

## LangChain：主智能体调用专家，专家持有底层工具

官方personal-assistant教程中，主管只有 `schedule_event`、`manage_email` 两个高层包装工具；日历专家持有 `create_calendar_event`、`get_available_time_slots`，邮件专家持有 `send_email`。这直接支持用户提出的专业分工：底层工具不必先挂载给主模型。[主管装配与分层说明](https://docs.langchain.com/oss/python/langchain/multi-agent/subagents-personal-assistant#4-create-the-supervisor-agent)

教程进一步在子Agent安装HITL、只在顶层提供checkpointer，审批对象仍是子实际调用的工具。因此独立工具集与从根处理审批可以共存；并不需要为了恢复而将底层工具添加进主绑定表。[子工具审批示例](https://docs.langchain.com/oss/python/langchain/multi-agent/subagents-personal-assistant#6-add-human-in-the-loop-review)

## Deep Agents：默认继承，显式工具替换

官方 `SubAgent` 字段表明确：未指定 `tools` 时继承主工具，指定后替代继承的工具列表；`model` 同样支持显式覆盖、否则继承。也可用 `CompiledSubAgent` 提交具有自己工具的已编译图。这是独立专家工具集的明确配置入口，没有要求工具先出现在主模型列表。[子配置与已编译目标](https://docs.langchain.com/oss/python/deepagents/subagents#subagent-dictionary-based)

这里说的是该工具字段，不代表最终工具只来自该列表；默认middleware也可能提供工具。当前项目并未安装Deep Agents，不能把滚动文档中的参数直接当作当前LangChain依赖的可用API。本项目仍需自己为子执行接通统一审批和依赖。

## Claude Code：只对子智能体开放的MCP

官方 `mcpServers` 支持子专用MCP：主会话不获得其工具，内联服务随子启动连接、结束断开，且有目录信任要求；字符串引用则复用父连接。管理端MCP限制仍覆盖子配置；此字段不适用于插件子智能体。[子MCP作用域](https://code.claude.com/docs/en/sub-agents#scope-mcp-servers-to-a-subagent)

子配置的 `tools`／`disallowedTools` 控制工具池，设置中的命令级 `permissions.deny` 对主和子都生效。这个案例说明“父没有该工具”和“全局禁止该操作”是两个不同条件。[工具限制与全局deny](https://code.claude.com/docs/en/sub-agents#restrict-which-tools-a-subagent-can-use)

## OpenClaw：针对指定目标的显式授权例外

官方给出入口智能体禁止执行／写文件、但委派给编码智能体的例子。需要操作者同时配置目标许可 `allowAgents` 与 `delegateToolsTo`；没有该授权时，原调用者工具上限仍有效。后者只放开请求者自身的 `tools.deny` 层，不解除全局、provider、sender、conversation、sandbox、继承限制和目标自身策略，也不是模型可提交的spawn参数。[编码目标的委派授权](https://docs.openclaw.ai/tools/subagents/tool-policy#delegate-tools-to-a-coding-agent)

该机制限定支持的原生跨目标路径和部署方式，不适用于任意backend；新增授权不升级既有子会话。它支持受控的专业分工，但不能概括成OpenClaw默认允许全部子能力独立扩张。

## 对本项目的设计输入与证据边界

**研究结论**：不存在“行业统一要求 `child.tools ⊆ parent.tools`”的规则。独立专家模式有明确官方案例：LangChain、Deep Agents、Claude子专用MCP、DeepSeek独立preset；Hermes偏继承限制，deer-flow按父工具组重装配再限制，OpenClaw需要显式目标授权例外。这个样本集合不用于估计市场占比，但足以证明“子有父未挂载的工具”是成熟的设计选择。

**本项目已确认的选择，非外部事实**：用户已同意本期固定子类型独立配置工具。工具显式选择时从完整目录装配，`None` 继承本次父工具，`[]` 无工具，禁止项及已有审批／实际权限仍生效。父只接收委派入口，不为通过恢复校验而额外挂载子工具；审批绑定按实际执行者选择。新稳定引用与旧内置名称的兼容由[第07票](../wayfinder/agent-management/implementation/07-fixed-subagent-capabilities.md)落实。

主未勾选某工具，意味着它不直接调用；若明确允许一个拥有该工具的子类型，则存在已获准的间接能力。界面应说明这一点。主工具变更仅影响继承型子集合；不能因主没选工具就拒绝独立子审批，也不能因主有同名工具就允许已经失效的子工具。

多层委派与已保存智能体委派按用户要求合并为[下一轮需求](../../.scratch/agent-delegation/PRD.md)，本期仍单层。[扩展指南](../wayfinder/agent-management/delegation-extension-guide.md)记录逐层能力、稳定父子归属、根审批恢复及整树停止的边界，不提前引入无消费者的递归框架。

本次未证明所有外部backend、第三方插件或动态profile路由遵循相同规则，也未验证恶意工具能否绕过宿主隔离。角色指令、任务提示或“只读工作”描述没有被当作执行授权证据。本轮只调查并更新规划文档，未修改产品代码、操作Git或将票据标为已完成。
