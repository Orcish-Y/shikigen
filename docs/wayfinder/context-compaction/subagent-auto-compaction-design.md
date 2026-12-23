# 固定子 Agent 自动压缩上下文与委派恢复

**第四票 · 实现说明 · 2026-12-21**　基于审批恢复简化后的代码 `d3b2e79`。验收记录见本地第四票。

[首版 PRD](../../../.scratch/context-compaction/PRD.md) · [第四票](../../../.scratch/context-compaction/issues/04-subagent-auto-compaction.md) · [开发方案](plan.md) · [长工具链设计](long-tool-turn-design.md)

**已完成的审批简化**　[审批恢复流程](../approval-recovery/simplification-plan.md)已取消整图签名校验。恢复时按当前策略处理审批，在中间件中核对工具调用 ID。审批记录保留 `execution.path`。

**第四票实现**　移除运行上下文中的 `delegation_path`，只向审批中间件传递直接委派来源，保留审批记录格式。由 `task()` 为子图创建不带事件写入回调的运行上下文。主图和子图共用 `ContextCompactionMiddleware`，通过配置字典传递自动压缩开关。子图独立压缩，实际用量计入所属 Run，运行详情只展示主图压缩步骤。

> 主图和子图共用一次 Run。压缩事件仅展示主图的压缩步骤，用量统计包含主图和子图的实际模型调用。

## 一、当前架构

[主图工厂](../../../packages/harness/shikigen/core/agent.py#L135) 创建主 Agent 时，先用 `build_task_tool()` 构建委派工具。此时还没有执行任何子任务。主模型请求调用 `task` 后，[委派工具](../../../packages/harness/shikigen/core/subagents.py#L164) 才为本次调用创建子图。

```text
创建主图
  _create_lead_graph()
    ├─ build_task_tool()  保存本次运行的委派配置和工具
    └─ create_agent()     创建主图

执行一次委派
  task(description, agent_type)
    ├─ 从父图上下文派生本次委派的上下文
    ├─ _create_subagent()  选择模型、系统提示词、工具和中间件
    ├─ sub_agent.ainvoke()  以委派任务原文开始执行
    └─ 将最终回答作为 task 的工具结果返回
```

当前固定类型为 `general` 和 `bash`。即使主模型同时发起两次 `general` 委派，也会分别创建子图。委派类型决定能力和提示词，每次调用的身份决定任务归属。子图支持工具审批、取消和恢复，始终装配摘要中间件，根据开关和实际模型容量决定是否自动压缩。

## 二、整体执行流程

主 Agent 和子 Agent 继承同一个运行开关，分别判断输入容量。每个子图只压缩本次委派的消息。子任务结束后，主图收到工具结果，在下一次主模型调用前按自己的预算重新判断。

```mermaid
flowchart TD
    A[主模型发起 task 调用] --> B[按本次委派创建子图]
    B --> C[委派任务原文进入子图]
    C --> D{开启自动压缩且子模型容量已知？}
    D -->|否| H[调用子模型]
    D -->|是| E{达到 80% 且有安全切点？}
    E -->|否| G[检查最终输入容量]
    E -->|是| F[尝试生成摘要，校验后决定是否替换子图消息]
    F --> G
    G -->|容量足够| H
    G -->|超限| X[报告子任务执行失败]
    H -->|请求工具| I{需要审批？}
    I -->|否| J[执行工具]
    I -->|是| K[暂停并等待决定]
    K --> P{恢复时按当前审批策略处理}
    P -->|批准或已无需审批| J
    P -->|仍需审批且拒绝| L[写入拒绝结果]
    P -->|决定与当前审批动作不匹配| X
    J --> M[收集完整工具组]
    L --> M
    M --> D
    H -->|最终回答| N[作为 task 结果返回主图]
    N --> O[主图在下次模型调用前独立检查]
```

图中展示普通委派的自动压缩流程。工具返回后，下一次模型调用会再次经过已装配的中间件。审批恢复时会按当前配置重新装配执行图，具体顺序见第九节。

## 三、复用摘要中间件

### 3.1 共用一套实现

复用[现有摘要中间件](../../../packages/harness/shikigen/middleware/summarization_middleware.py)。主图和每次委派各自创建实例。继续使用 LangChain 官方 `SummarizationMiddleware` 的默认提示词、摘要生成器、最近 20 条消息的保留规则和工具配对逻辑。沿用 `trim_tokens_to_summarize=None` 和 120 秒总超时。

`abefore_model()` 估算输入并尝试压缩，`awrap_model_call()` 检查最终准备发送的输入。摘要无效或未能缩小输入时保留原消息，再依据容量决定能否继续调用模型。

### 3.2 保留委派任务原文

`task()` 将 `description` 包装成一条 `HumanMessage`。第二票的轮内切分逻辑已经会保留最近一条普通用户消息，并排除带摘要标记的消息。因此可以直接把委派任务当作本轮入口。

假设子 Agent 执行了 16 组工具，每组只有一次调用和一个结果。达到触发线且切点安全时，前 6 组可以纳入摘要，后 10 组共 20 条原文保留。子图下一次调用使用以下顺序。

```text
上下文摘要，涵盖较早工具组的进展
委派任务原文，只保留一份
第 7～16 组工具请求及结果
```

并行工具请求及其全部结果必须成组处理，必要时保留超过 20 条。再次压缩时将旧摘要与较早的已完成工具组一起总结。没有安全切点时不强行截断。单个大结果即使跨过触发线，也可能无法压缩。

### 3.3 直接重命名中间件

将 `LeadSummarizationMiddleware` 改为 `ContextCompactionMiddleware`，同步修改主图、子图、测试导入、节点名称断言和测试替换路径。保留现有模块文件名即可。

默认节点名随类名从 `LeadSummarizationMiddleware.before_model` 变为 `ContextCompactionMiddleware.before_model`。恢复时已不再比较整张图的签名，旧审批记录里的 `graph_signature` 也不参与判断。[暂停信息收集器](../../../packages/harness/shikigen/core/graph_pause.py#L60)仍会检查根快照中的待执行节点是否存在。只要重命名没有影响待执行节点，就不会仅因摘要节点改名而拒绝恢复。

本票不增加旧节点别名或迁移逻辑。用暂停、重启和恢复测试验证新节点名下的执行流程。

## 四、自动压缩开关如何继承

### 4.1 现有配置链路

```text
AgentConfiguration
  → AgentRunConfiguration
  → AgentService.create_run_agent()
  → create_lead_agent()
  → _create_lead_graph()
      ├─ 将自动开关传给主图的摘要中间件
      └─ build_task_tool() 保存本次运行的选项
           → _create_subagent() 将相同开关传给子图的摘要中间件
```

### 4.2 通过配置字典传参

`build_task_tool()` 接收一个用于委派装配的配置字典。参数名为 `options`，使用 `TaskToolOptions`（`TypedDict`）声明支持的键。首版只放 `auto_compaction_enabled`。示例为 `options={"auto_compaction_enabled": False}`。

- 主图显式传入本次运行的布尔值。直接调用工厂时，省略字典或缺少该键均默认开启，显式传入的 `False` 必须保留。
- 工厂构建工具时读取该值，内部的 `_create_subagent()` 通过闭包使用。后续新增委派选项可以扩展字典。
- 现有的模型、工具注册表、子模型工厂和 `subagents` 类型配置保持原有职责。避免把本次运行的一个开关混入长期保存的子模型和工具配置。
- 配置只传给 Python 工厂。模型调用 `task` 时依旧只提供 `description` 和 `agent_type`，不能覆盖开关。

### 4.3 不增加运行上下文字段

开关在创建执行图时已知。沿用第三票的运行配置，不在每次委派时重新查询智能体设置，也不向 `AgentRunContext` 添加同名字段。审批恢复时，[恢复入口](../../../packages/harness/shikigen/runtime/recovery.py#L161)按当前配置重新装配主图。子图继承这次装配使用的开关。即使此时已关闭自动压缩，子图仍可使用快照中已有的摘要。

## 五、独立计算子模型预算

在 [\_create_subagent()](../../../packages/harness/shikigen/core/subagents.py#L114) 中先解析一次实际执行模型，得到 `subagent_model`。有模型覆盖时使用对应模型，否则沿用主模型。显式配置错误时沿用现有报错行为。将同一个已解析的模型实例传给摘要中间件和 `create_agent()`。

摘要中间件接收子模型、拼接了可用工具说明的完整子系统提示词，以及子图实际可调用的工具列表。由 [resolve_model_input_token_limit()](../../../packages/harness/shikigen/core/model.py#L23) 解析有效输入上限。保留原有字符串模型入口时，应先解析为实际模型对象，再读取模型能力。

| 运行开关 | 主模型容量 | 子模型容量 | 主图启用自动压缩 | 子图启用自动压缩 |
| --- | --- | --- | --- | --- |
| 开启 | 已知 | 已知 | 是 | 是 |
| 开启 | 未知 | 已知 | 否 | 是 |
| 开启 | 已知 | 未知 | 是 | 否 |
| 开启 | 未知 | 未知 | 否 | 否 |
| 关闭 | 任意 | 任意 | 否 | 否 |

例如主模型有效输入上限为 128,000，预计输入 18,000，尚未达到 102,400 的触发线。子模型有效输入上限为 32,000，预计输入 28,000，已越过 25,600 的触发线。此时只有子图尝试寻找安全切点。两边使用相同模型时，因消息和工具不同，触发时机也可能不同。

## 六、checkpoint 与委派隔离

### 6.1 同一个 Run 内如何隔离消息

同一会话使用同一个 `thread_id`。根图和每次委派分别在自己的 checkpoint 命名空间内读写消息。下图中的 A、B 仅为示意，不用于构造或解析实际命名空间。

```text
会话
├─ 根图      用户请求 → task A 和 task B 的调用 → 两个工具结果
├─ 子图 A    摘要 A → 任务 A 原文 → 近期工具组 A
└─ 子图 B    摘要 B → 任务 B 原文 → 近期工具组 B
```

复用现有委派调用和 LangGraph 的子图持久化机制。无需按智能体类型缓存摘要，也无需额外分配业务会话、创建摘要表或自行拼接命名空间。

摘要通过官方消息替换机制更新子图状态。下一次子模型调用可以直接使用更新后的消息，checkpoint 沿用默认异步保存方式。恢复以实际保存的快照为准。第四票中的“先保存再调用”按图状态更新顺序理解，不能据此推断 SQLite 已经落盘。

根图的业务历史保留委派请求和工具结果。现有业务库不会把子图每一条内部工具消息逐条导入主会话。子图快照中保留执行所需的摘要和近期原文，不另建一份子任务过程日志。

### 6.2 每次委派只记录直接父子关系

当前只支持单层委派，子 Agent 不会再调用 `task`。第四票移除了运行时路径累加，保留审批记录格式。

| 位置 | 修改前 | 修改后 |
| --- | --- | --- |
| `AgentRunContext.delegation_path` | 读取父图路径，追加本次调用，再把路径传给子图 | 已删除。[task()](../../../packages/harness/shikigen/core/subagents.py#L191) 创建子图上下文时只关闭事件写入 |
| `DelegationOrigin.path` | 把同一条路径和父图快照坐标传给审批中间件 | 直接传递本次 `task` 调用 ID、子 Agent 类型和父图快照坐标 |
| [审批动作的 execution.path](../../../packages/harness/shikigen/contracts/events.py#L31) | 记录这次审批来自父图的哪一次委派，供恢复时核对 | 保留单元素列表，由审批中间件生成，原有记录仍可读取 |

改动后，各项信息的归属如下。

| 信息 | 放在哪里 | 用途 |
| --- | --- | --- |
| `thread_id`、`run_id` | [AgentRunContext](../../../packages/harness/shikigen/core/context.py#L14) | 子图沿用所属会话和本次运行的身份 |
| `append_event` | 同一上下文中的可选回调 | 父图保留原回调，子图设为 `None`，详见 7.2 |
| `tool_call_id`、`agent_type`、`parent_checkpoint` | [DelegationOrigin](../../../packages/harness/shikigen/core/context.py#L7) | 标识直接父图发起的那次 `task` 调用、子 Agent 类型和父图快照，供子图审批使用 |
| 子图快照坐标和中断 ID | LangGraph checkpoint 与审批记录 | 定位暂停状态，将用户决定交给对应中断 |

`task()` 直接从 `runtime.tool_call_id` 和本次 `agent_type` 取得委派身份。有可用的执行快照时，读取直接父图的坐标并构造 `DelegationOrigin`，传给子图审批中间件。这里的 `tool_call_id` 是父图调用 `task` 的 ID。子图内的 `write_file` 等工具调用有各自的 ID。没有 checkpoint 的直接调用沿用现有行为，不为压缩额外要求快照。

### 6.3 为什么审批记录仍保留直接委派来源

假设主图并行发出 `task-A` 和 `task-B`，两个 `general` 子图都请求 `write_file`，且子图内部的工具调用 ID 恰好都为 `call-1`。用户可以批准 A、拒绝 B。

- 暂停时，[委派审批校验](../../../packages/harness/shikigen/core/graph_pause.py#L137)通过 `execution.path` 核对父图里的 `task-A` 或 `task-B`，再按父子快照坐标和中断 ID 核对审批来源。当前实现明确要求路径长度为 1。
- 恢复时，用户按中断 ID 提交各自的决定。每个子图的审批中间件只核对分配给自己的决定是否对应原来的 `call-1`。

因此，子图运行时无需携带祖先路径。审批记录仍要保留直接委派来源，子图摘要也无需按工具调用 ID 查找。第四票只覆盖现有单层委派。

## 七、子 Agent 只返回结果，压缩过程不写入运行详情

### 7.1 父模型能看到什么，运行详情又能看到什么

任务结果和运行事件通过两个独立的入口传递。父模型通过工具结果获取任务结论，用户通过运行事件查看主图压缩步骤。

**路径一，返回任务结果。** [task()](../../../packages/harness/shikigen/core/subagents.py#L204) 等待子图结束，只返回 `result["messages"][-1].text`。主模型下一次收到的是 `task` 的工具结果。[GraphEventAdapter](../../../packages/harness/shikigen/core/graph_events.py#L30) 也只接收根命名空间的消息和状态。子图内部的摘要和工具轨迹不会因此成为主模型的输入。

**路径二，主动写入运行事件。** `runtime.context.append_event` 是可选的回调字段。项目正常运行时，Runtime 已经把它绑定到当前会话和 Run。它可以直接写入运行事件，完全绕开图消息转换。创建子图时必须显式清空回调，否则子图会继承这个入口。

| 步骤 | 当前实现 | 产生的效果 |
| --- | --- | --- |
| 1 | [Run 执行器](../../../packages/harness/shikigen/runtime/run_execution.py#L241) 使用 `partial` 绑定 `thread_id`、`run_id` | 后续调用无需再传运行身份 |
| 2 | [执行循环](../../../packages/harness/shikigen/core/loop.py#L119) 创建 `AgentRunContext` | 主图取得这个回调 |
| 3 | [委派工具](../../../packages/harness/shikigen/core/subagents.py#L191) 调用 `replace(context, append_event=None)` | 子图沿用运行身份，关闭过程事件写入 |
| 4 | `sub_agent.ainvoke(..., context=context)` | 子图中间件读取到的回调为 `None` |
| 5 | [摘要中间件](../../../packages/harness/shikigen/middleware/summarization_middleware.py#L183) 将回调交给记录器 | 子图照常生成并验证摘要，记录器跳过事件写入 |
| 6 | [事件接入器](../../../packages/harness/shikigen/runtime/run_events.py#L228) 持久化并广播主图压缩事件 | 用户可以在运行详情看到事件，父模型不会因此收到一条消息 |

主图的回调始终保留，子图结束后主图可以继续记录自己的压缩事件。

**改动前的本地实验。** 使用模型替身发起一次真实的 `task` 委派，在临时子图中间件中调用现有 `CompactionRecorder`，用内存回调收集事件。子图路径为 `general / task-A`，子图和主图持有同一个回调对象。传入该回调时收到 `compaction_started` 与 `compaction_completed`，改传 `None` 后收到零条。父图的工具结果始终只有 `child result`。这个实验验证了回调继承和记录器行为，没有实际请求摘要模型或写入数据库。

### 7.2 在 task() 创建子图上下文时关闭事件写入

由委派入口决定子图能否向 Run 写入过程事件。在已有 `AgentRunContext` 的情况下，`task()` 通过 `replace(context, append_event=None)` 创建子图专用的上下文副本，再传给 `sub_agent.ainvoke()`。父图上下文保持原样。首次委派和审批恢复后重新进入 `task()` 都遵循同一规则。

| 执行位置 | 运行上下文中的回调 | 记录器行为 |
| --- | --- | --- |
| 主图 | Runtime 注入的 `append_event` | 照常写入压缩开始和结果 |
| 每次委派的子图 | `None` | 生成并校验摘要，跳过事件写入 |
| 直接执行且未提供上下文或回调 | 无 | 沿用现有的无回调行为 |

这项选择会关闭子图通过 `append_event` 主动写入的**全部**过程事件。已有审批通过中断和运行状态变更处理，用量通过模型回调收集。两者继续生效。将来若要公开其他子图过程事件，再单独设计允许写入的范围。

### 7.3 摘要中间件无需判断当前 Agent 的身份

`ContextCompactionMiddleware` 保持现有的回调读取逻辑，直接将当前可用的回调交给 `CompactionRecorder`。无需读取委派路径、解析 checkpoint 命名空间或增加 `is_subagent` 开关。主图和子图使用完全相同的预算检查、摘要生成与消息替换流程。

### 7.4 公开压缩事件的格式保持不变

只有主图发出压缩事件，沿用 `compaction_id` 关联开始和结果即可。`CompactionEstimate` 和事件 `metadata` 都无需新增来源字段。[公开事件转换](../../../app/run_contract.py#L130)、HTTP、SSE 和前端运行详情继续沿用现有协议。

### 7.5 为什么仍保留 CompactionRecorder

[CompactionRecorder](../../../packages/harness/shikigen/middleware/compaction.py#L18) 同时承担三个职责。

1. `on_llm_end()` 检查摘要模型是否因达到输出长度限制而中断。被截断的摘要不能采用。
2. `complete_summary()` 返回本次压缩的标识，供中间件设置摘要消息 ID。
3. `_publish_event()` 在有回调时写入事件。回调为 `None` 时直接返回。

子图仍需要前两项。复用记录器已有的可选回调即可关闭第三项。成功、失败、未采用和取消分支都走同一个写入出口，避免给每个分支分别加判断。实际模型用量由独立的 `TokenTracker` 收集。

### 7.6 最终的可见范围

| 内容 | 父模型的对话输入 | 运行详情、聊天与公开 SSE |
| --- | --- | --- |
| 主图发出的 task 请求和子任务最终结果 | 保留 | 按现有工具消息展示 |
| 子图压缩开始、完成、失败、未采用 | 不进入 | 不产生相应事件 |
| 子图摘要正文、内部工具轨迹 | 不自动并入 | 不新增过程展示 |
| 子图需要人工审批的动作 | 不额外注入对话消息 | 保留已有审批交互 |
| 子图摘要模型用量 | 不进入 | 计入 Run 汇总用量 |
| 主图压缩步骤 | 不作为对话消息发送 | 保留现有压缩事件 |

“只返回结果”限定正常委派的输出。需要用户决定的审批、运行失败和取消仍按已有规则处理。子图的压缩失败若能回退到原文，就继续执行。若最终输入超限导致任务失败，用户仍应看到运行错误。

## 八、根 checkpoint 的一致性校验

[validate_run_checkpoint_consistency()](../../../packages/harness/shikigen/runtime/run_consistency.py#L68) 用当前 Run 的压缩成功事件和根快照中的摘要 ID，判断哪些早期完整工具组允许从根快照中移除。

本票决定在来源处阻止子图写压缩事件。根图收到的 `compaction_completed` 仍只来自主图，现有校验可以保持不变。子图的摘要 ID 只用于自身消息，不需要在根图事件中找到对应记录。无需增加委派来源过滤、额外边界 ID 或独立的子图结算流程。

验收时同时覆盖“只有子图压缩”和“主图、子图都压缩”。前者运行详情应有零条压缩事件，后者只应当出现主图的开始与结果，两种情况都必须能正常结算并继续发送。

## 九、审批恢复与压缩顺序

### 9.1 第四票只调整委派来源的传递方式

[审批中间件生成动作时](../../../packages/harness/shikigen/core/approval.py#L74)，将直接委派来源转换为单元素的 `execution.path`，沿用原有的父子快照坐标和子工具调用 ID。这样可以删除运行上下文里的路径，同时保留现有审批记录和读取逻辑。

### 9.2 先处理审批，再检查下一次模型调用的输入

1. **暂停。** 子模型请求调用需要审批的工具。若此前已经压缩，子图快照中应保留摘要、委派任务原文、近期工具组和这次待审批请求。等待期间不调用摘要模型。
2. **恢复前核对原请求。** [恢复入口](../../../packages/harness/shikigen/runtime/recovery.py#L161)按当前配置装配执行图，从指定根快照读取中断，核对原委派和子图快照。[审批事务](../../../packages/harness/shikigen/runtime/run_transitions.py#L459)校验用户提交的决定，只在交给 LangGraph 的决定副本中补入原工具调用 ID。
3. **恢复执行。** LangChain 按当前策略重新判断哪些调用需要审批。仍需审批时，[项目中间件](../../../packages/harness/shikigen/core/approval.py#L68)核对工具调用 ID，再交给官方中间件处理决定。若工具仍可用且当前已无待审批动作，即使用户拒绝了旧请求，工具也会按最新策略执行。决定数量或调用 ID 不匹配时，Run 按执行失败收尾。
4. **准备下一次子模型调用。** 收到工具结果或拒绝反馈后，若子图还需要调用模型，已装配的压缩中间件才会检查输入。恢复本身不会触发摘要，也不会重新执行审批前已经完成的工具。

例如，子图压缩后请求 `write_file`，用户在重启应用后批准。若审批规则保持不变，子图应复用已保存的摘要，执行一次写入。写入结果使输入再次达到阈值时，才会在下次模型调用前尝试新一轮压缩。若恢复时已关闭自动压缩，已有摘要仍保留，后续不再自动生成新摘要。

## 十、并行委派和锁

每次委派使用单独的执行图、摘要中间件和子图命名空间。每次触发压缩都创建独立的记录器。两个同类型任务允许同时请求摘要模型，不按类型共用摘要，也不加一把覆盖所有委派的摘要锁。

沿用现有会话占用机制、checkpoint 存储同步和 Run 事件写入锁。子图压缩步骤不走事件写入。主图的压缩事件、审批和运行终态仍由原有机制协调。

## 十一、Token 用量

[执行循环](../../../packages/harness/shikigen/core/loop.py#L112) 将 [TokenTracker](../../../packages/harness/shikigen/callback_handler/token_tracker.py) 注册到模型回调链。保留这一条统计路径，不给子图再装一个计量器，也不按压缩事件数量推算调用次数。

例如主图调用对话模型 2 次，子图调用对话模型 12 次并实际完成 1 次摘要调用，正常回调应累计 15 次。此时若主图没有压缩，运行详情仍然有零条压缩事件。用量统计与步骤展示彼此独立。审批恢复后核对暂停前后的累计用量，避免旧调用再次入账。

## 十二、异常与取消

| 场景 | 子图行为 |
| --- | --- |
| 摘要失败、超时、空白或被截断 | 沿用原消息，发送前检查容量 |
| 摘要未缩小输入 | 放弃候选摘要 |
| 无安全切点 | 不压缩，容量允许时继续 |
| 最终输入超限 | 沿用现有 `SubagentExecutionError` 路径报告失败，可能结束整个 Run |
| 生成摘要时取消 | 向上传播取消信号，等待既有收尾完成，不写子图压缩事件 |
| 等待审批时取消 Run | 不恢复执行，待审批的工具不执行 |
| 提交拒绝决定 | 当前仍需审批且决定匹配时，返回拒绝反馈。若当前已无待审批动作，按第九节处理 |
| checkpoint 保存失败 | 沿用运行错误处理，恢复只依赖已保存的状态 |

关闭开关或模型容量未知时，中间件跳过自动压缩和最终输入容量检查，仍然识别手动命令。

## 十三、修改范围

| 位置 | 实际改动 |
| --- | --- |
| [core/agent.py](../../../packages/harness/shikigen/core/agent.py) | 引用新类名，向委派工厂传入配置字典 |
| [core/context.py](../../../packages/harness/shikigen/core/context.py) | 移除 `AgentRunContext.delegation_path`，将 `DelegationOrigin` 改为直接保存本次委派身份和父图快照坐标 |
| [core/subagents.py](../../../packages/harness/shikigen/core/subagents.py) | 接收配置字典，向中间件传入子模型和自动开关。构造直接委派来源，创建 `append_event=None` 的子图上下文 |
| [core/approval.py](../../../packages/harness/shikigen/core/approval.py) | 生成审批记录时将直接委派来源转换为现有的单元素列表，保留父子快照和子工具身份 |
| [middleware/summarization_middleware.py](../../../packages/harness/shikigen/middleware/summarization_middleware.py) | 重命名为 `ContextCompactionMiddleware`，沿用现有记录器调用方式 |
| [主图压缩测试](../../../tests/test_compaction_graph.py) | 更新节点名及测试替换路径，保留主图事件回归 |
| [委派测试](../../../tests/test_task_tool.py)、[固定子 Agent 集成测试](../../../tests/test_fixed_subagents_api.py)、[用量测试](../../../tests/test_run_usage.py) | 增加装配、隔离、恢复和用量验证 |

沿用现有的 `GraphPauseCollector`、审批事务和 `_process_decision()`。未修改 `CompactionRecorder`、`CompactionEstimate`、`DelegatedApproval` 的持久化格式、根快照一致性校验、执行循环、事件公开协议、前端或数据库结构。

## 十四、验收方案

本票涉及 checkpoint、审批恢复和并行委派，按高风险改动验证。使用可记录请求的模型替身、真实执行图、HTTP/SSE 和文件型 SQLite。下表列出验收场景，执行结果和覆盖范围见[第四票](../../../.scratch/context-compaction/issues/04-subagent-auto-compaction.md)。

| 编号 | 场景 | 需要核对的结果 |
| --- | --- | --- |
| T01 | 默认配置、缺键、显式关闭 | 两类子图的自动压缩行为符合预期，模型可见的 task 参数保持不变 |
| T02 | 主子模型容量分别已知或未知 | 各自独立判断，小窗口子模型可先压缩 |
| T03 | 工具返回后跨线 | 下一次对话请求含摘要、任务原文和近期完整工具组 |
| T04 | 重复压缩与单个超大结果 | 合并旧摘要，不丢任务原文，无安全切点时正确判断超限 |
| T05 | 两个 general 并行，另测 general 与 bash | 不同任务标记、摘要、工具结果和子图快照不串用 |
| T06 | 压缩后审批，文件型 SQLite 重启再批准 | 恢复原委派，已有工具不重跑，批准的工具只执行一次 |
| T07 | 审批规则不变，工具结果使输入跨线，另测拒绝 | 先处理审批，下一次模型调用前再检查。拒绝时不执行对应工具 |
| T08 | 生成摘要时取消、等待审批时取消 | 正确收尾，未获批准的工具不执行，后续可继续使用会话 |
| T09 | 子图压缩成功、失败、未采用及取消 | 持久事件、实时 SSE 和历史重放中均无子图压缩事件，摘要正文不泄漏 |
| T10 | 主图和子图都压缩 | 只有主图压缩事件成对出现，根快照结算和续发正常 |
| T11 | 模型报告用量并经历审批恢复 | 对话和摘要调用按实际报告累计一次，不因关闭子图事件漏计 |
| T12 | 主图节点重命名 | 主图开关、取消和同版本审批恢复相关测试使用新名称并通过 |
| T13 | 同一个父图并行发起两次委派 | 两个子图沿用父图的会话和 Run，回调均为空。父图回调在委派前后保持可用，子图不依赖运行时委派路径 |
| T14 | 两个同类型子图的内部工具调用 ID 相同，审批规则不变 | 各自的 `execution.path` 仅含对应的父图 task 调用，子图快照各自独立。分别批准和拒绝后仅获批工具执行一次 |
| T15 | 审批恢复后子图再次触发压缩 | 子图仍不写过程事件，审批可见、用量完整，父图后续压缩仍可记录 |
| T16 | 子图压缩后暂停，恢复前关闭自动压缩 | 子图复用已保存的摘要，委派原文只出现一次。即使后续输入达到触发线，也不再发起自动摘要调用 |

并行测试按任务标记分配模型响应，避免依赖执行先后顺序。验证子图确实发生过压缩时，直接检查摘要模型调用、下一次对话请求和子图快照。只断言“没有压缩事件”无法排除中间件根本没有运行。

## 十五、开发与验证顺序

1. 先验证直接委派来源、子图上下文和审批记录格式，移除运行时路径累加。再接入配置字典和重命名后的中间件，保持模型可见参数不变。
2. 验证小窗口子模型确实压缩，同时确认子图记录器没有写入事件，主图事件保持不变。
3. 验证同类型并行委派、重复压缩、超限及失败回退。
4. 通过文件型 SQLite、审批继续、取消、运行用量和 HTTP/SSE 重放完成集成验收。

## 十六、设计结论

每次委派只记录直接父子关系。`task()` 创建子图上下文时关闭事件写入，摘要中间件无需识别主子图。主图和子图共用本次装配时的自动压缩开关，审批恢复时按当前配置重新装配。模型预算和摘要归各自执行图，工具最终结果返回主图，实际用量归所属 Run。用户可以看到主图的压缩步骤和必要的审批、错误及终态，子图内部压缩过程不进入运行详情。
