# 第 08 票｜删除智能体与保留历史会话开发设计

本文记录第 08 票的设计与实现，开发前源码基线为 `344a679`。第 08 票依赖的第 04、06 票都已完成。第 09 票「草稿的临时多轮测试」可以独立推进。[开发票](../../../.scratch/agent-management/issues/08-delete-agent-and-retain-history.md)、[首版规格](../../../.scratch/agent-management/PRD.md#implementation-decisions)

## 1. 用户流程与状态规则

用户在预览页选择自建智能体，点击「删除智能体」并确认。删除成功后，该项从管理列表与新会话选择器消失。打开原有会话仍能看到它的名称、图标、「已删除」标记、消息和运行记录，输入区无法继续发送。后来创建同名智能体会分配新的 ID，旧会话仍归属原 ID。

| 删除时看到的已提交状态 | 后端行为 | 用户反馈 |
| --- | --- | --- |
| 内置智能体 | 拒绝，保留配置及所有运行 | 内置项无删除入口 |
| 当前默认智能体 | 在触碰任何关联 Run 前拒绝 | 提示先切换默认智能体 |
| 自建智能体有任一 `running` Run | 拒绝整个请求，同一智能体的待审批 Run 也原样保留 | 提示等待任务结束，或先在会话中取消 |
| 自建智能体的活动 Run 全为 `interrupted` | 取消全部关联的待审批 Run，使审批失效，收尾成功后软删除 | 历史显示实际取消结果，旧审批无法继续 |
| 无活动 Run，或历史只有终态 | 直接软删除，保留 `completed`、`error`、`cancelled` 的原有事实 | 删除成功，历史仍可阅读 |
| 已停用的自建智能体 | 按相同规则检查默认身份及活动 Run | 可以从管理列表主动选择并删除 |

固定 `general`、`bash` 的审批暂停属于主会话同一个 Run。删除该主智能体时走同一取消入口。工具、模型和系统指令继续保留在已删除的配置条目里，删除操作只把 `is_deleted` 设为 `true`。

## 2. 当前实现与需要补齐的部分

| 位置 | 已有能力 | 第 08 票需要补齐 |
| --- | --- | --- |
| [AgentConfiguration](../../../packages/harness/shikigen/contracts/agents.py)、[AgentStore](../../../packages/harness/shikigen/persistence/agent_store.py) | 已有 `is_deleted`、整份 JSON 文件版本校验、原子替换和配置锁 | 接入删除配置变更，提交前再次校验版本、身份和默认指定 |
| [AgentService](../../../packages/harness/shikigen/runtime/agents.py)、[ThreadService](../../../packages/harness/shikigen/runtime/threads.py)、[RunService](../../../packages/harness/shikigen/runtime/runs.py) | 新建会话、创建 Run、继续审批共用 `coordinate_execution()`，运行配置读取拒绝已删除项 | 将删除加入同一协调，由 `RunService` 提供按智能体查活动 Run 的入口，并复用会话锁与取消流程 |
| [RunStore](../../../packages/harness/shikigen/persistence/run_store.py)、[ChatStore](../../../packages/harness/shikigen/persistence/chat_store.py) | 有按单个会话判断活动 Run 的查询，也有供启动恢复的全库非终态查询 | 为 `RunService` 提供按 `agent_id` 读取已提交活动 Run 的查询 |
| [RunExecutionCoordinator](../../../packages/harness/shikigen/runtime/run_execution.py)、[RunTransitions](../../../packages/harness/shikigen/runtime/run_transitions.py) | 取消会等待本地执行收尾，结束 checkpoint，并写入 `approval_invalidated` 与 `run_cancelled` 等事实 | 让删除复用待审批 Run 的取消与一致性核对，处理批次内的失败 |
| [智能体预览投影](../../../packages/harness/shikigen/runtime/agent_previews.py)、[会话历史投影](../../../packages/harness/shikigen/runtime/threads.py) | 管理列表过滤已删除条目，历史按原 ID 读取包含已删除条目的配置 | 通过正式删除入口、重启和历史查询验证现有投影 |
| [智能体管理页](../../../frontend/src/components/agents/AgentsWorkspace.tsx)、[会话状态](../../../frontend/src/conversation-state.ts) | 管理页已有配置动作的刷新与核实流程。会话已有删除标记，以及发送和审批的禁用条件 | 增加删除确认、错误反馈及删除结果向已加载会话传播 |

## 3. 后端接口与职责

### 删除入口

建议沿用工具删除及智能体默认／启停接口的写入契约，提供 `DELETE /api/agents/{agent_id}`，请求体包含当前目录读取得到的 `version`。只有软删除配置提交成功才返回 `204`。前端通过 `GET /api/agents` 刷新目录，通过现有会话接口读取历史及运行事实。

| 结果 | 建议响应 | 处理方式 |
| --- | --- | --- |
| 删除成功 | `204` | 刷新目录和会话。刷新失败时保留已确认的删除结果，并提供重读 |
| 目标不存在或已删除 | `404` | 刷新目录。遇到前一次请求断线，用读取结果核实目标状态 |
| 内置、默认、运行中、配置版本冲突 | `409` | 返回实际阻止原因。默认项提示切换，运行中提示结束或取消，版本冲突提示重新读取 |
| 请求体不符合契约 | `422` | 请求在进入删除协调前被拒绝 |
| 配置／存储暂不可用、取消收尾失败 | `503` | 提示核实智能体和相关 Run，部分取消可能已提交 |

HTTP 路由从 Runtime 取得共享的 `AgentService`、`RunService` 和 `ApplicationLifecycle`，每次请求用这些依赖创建 `AgentDeletion`。删除规则由 `AgentDeletion` 执行，`ApplicationLifecycle.accept()` 持有整次操作，沿用既有请求断开与应用退出的约定。协调入口通过 `AgentService` 检查智能体配置和提交软删除，通过 `RunService` 查询关联 Run、协调会话锁并取消待审批运行。普通 Python 调用也可用同一组依赖创建并调用 `AgentDeletion`。

### 集中查询与取消

查询的调用链为 `删除协调 → RunService → ChatStore → RunStore → SQLite`。在 `RunService` 增加以 `agent_id` 为输入的活动 Run 查询。底层在 SQLite 中用 `runs.thread_id` 连接 `threads.id`，按 `threads.agent_id` 筛选，返回已提交的 `running`、`interrupted` 及对应的 `thread_id`、`run_id`。一次查询覆盖该智能体的所有会话，删除协调拿到完整结果后先检查 `running`，再决定是否取消 `interrupted`。

`RunService` 需要从持久层读取这两类状态。发送先把 Run 提交为 `running`，随后才装配 Agent 并注册本地句柄。等待审批时，本次执行退出会移除句柄，已提交的 `interrupted` 仍可在重启后读取。`ExecutionRegistry` 在取消链路内用于定位仍在本进程中的执行并等待它退出。[发送接收](../../../packages/harness/shikigen/runtime/runs.py#L119)、[执行收尾](../../../packages/harness/shikigen/runtime/run_execution.py#L471)

对需要取消的 Run，由 `RunService` 复用现有执行协调器和状态转换，等待本地执行退出并完成持久化核对。待审批动作通过 `approval_invalidated` 失效，Run 写为 `cancelled`。已完成工具的历史结果和真实副作用保留。

固定子智能体的拥有者已是当前会话的 Run。未来接入已保存智能体委派时，在 `RunService` 的活动查询接口背后纳入实际参与的子执行关系，并让委派接收加入相同协调。当前查询使用现有身份和 Run 状态即可。[委派扩展指南第 3.7、4、6 节](delegation-extension-guide.md#37-删除与启停检查保留可扩展的查询位置)

## 4. 并发与提交顺序

### 推荐的锁顺序

现在发送和审批继续先获取会话锁，再进入 `AgentService.coordinate_execution()`。如果删除持有智能体接收锁后调用公开的 `RunService.cancel_run()`，后者会等待会话锁。此时审批可能正持有该会话锁并等待智能体接收锁，两个请求会彼此等待。

建议保留现有入口的加锁顺序，在删除协调中做发现和复核两步。

1. **发现影响范围。** 短暂进入 `coordinate_execution()`，读取当前配置，检查目标、默认指定和请求版本，再通过 `RunService` 查询活动 Run。看到 `running` 即拒绝。记录待审批涉及的会话 ID，释放接收锁。
2. **获取会话锁。** 复用 `RunService` 的会话锁，按稳定的 `thread_id` 顺序获取需要的锁。显式取消和会写入恢复结果的读取也使用这些锁，保证同一 Run 的收尾串行。
3. **重新进入智能体接收锁。** 重读配置，并通过同一个 `RunService` 查询再次读取整个活动集合。此时发现 `running` 就整体拒绝。如果出现尚未锁住的 `interrupted` 会话，释放已持有的锁后重新获取，并按同一顺序复核。只有复核通过后才执行取消。此步骤确定谁先获得删除或执行的权利。
4. **取消后提交软删除。** 保持第 3 步的协调，由 `RunService` 在已有会话锁保护下调用与公开取消共用的执行协调器。全部取消收尾成功后，用 `AgentStore.update_configuration()` 检查请求版本并在变更函数中复核默认与内置保护，再原子写入 `is_deleted: true`。有结果后释放锁。

配置更新只在 `AgentStore` 的同步提交段内持有共享文件锁。删除在等待运行收尾时仍允许工具库独立提交。如果工具库更新改变了整文件版本，最终保存返回版本冲突。活动查询释放 SQLite 读锁后再调用取消，避免业务事务锁挡住 checkpoint 独立连接的写入。接收锁只覆盖删除所需的资格检查、待审批收尾与提交，运行中的模型或工具继续沿用已有执行生命周期。

发送、审批继续与删除使用同一个智能体接收锁。删除检查时，由 `RunService` 读取当时已提交的 Run 状态。当前的 `running` 从发送被后端接收时开始，涵盖 Agent 装配和后续模型执行。

| 竞争场景与检查时的状态 | 结果 |
| --- | --- |
| 发送先被接收，删除检查时 Run 仍为 `running`，例如 Agent 还在装配 | 删除受阻，所有待审批任务仍保留 |
| 审批响应先被接收，删除检查时 Run 仍为 `running` | 删除受阻，其他待审批任务仍保留 |
| 发送先被接收，删除检查时 Run 已进入终态 | 跳过该 Run，按该智能体其余关联 Run 的当前状态决定 |
| 发送先被接收，删除检查时 Run 已进入 `interrupted`，且该智能体无 `running` Run | 走待审批取消流程，收尾成功后允许删除 |
| 删除已获准并完成提交 | 后到的新会话、新 Run 或审批继续在重新读取状态时被拒绝 |
| 新会话先创建成功，尚无活动 Run | 允许删除。该会话保留原归属，之后只能阅读 |
| 先设置目标为默认 | 删除以最新配置拒绝，不取消任何待审批 Run |
| 先删除目标 | 设置默认时发现目标已删除或版本已变化，默认指定保持一致 |

### 部分提交与重试

本票包含三个独立的提交位置。Run 状态和审批事件在聊天 SQLite 事务中写入。checkpoint 终态由 SDK 独立写入。智能体软删除由配置文件原子替换。正式运行共用一个 SQLite 文件，业务与 checkpoint 分别通过各自的连接提交。

| 故障位置 | 保留的事实 | 请求后如何核实 |
| --- | --- | --- |
| 初次检查或复核发现资格／版本冲突 | 配置与所有审批保持原状 | 读取智能体目录和相关 Run |
| 某个待审批 Run 取消失败 | 结束本次删除，配置仍有效。此前成功取消的 Run 保留，失败 Run 两侧以各自已提交事实为准 | 查 Run 状态、审批事件及已有 checkpoint 诊断。重试从当前活动集合开始 |
| 所有取消完成后，文件版本变化或替换失败 | 智能体仍存在，已提交的 `cancelled` 和 `approval_invalidated` 保留 | 刷新目录及运行事实，用户核对后重新确认删除 |
| 响应丢失或后台已提交但刷新失败 | 请求端尚不知配置结果，或已知删除但目录视图陈旧 | 重新读取目录和相关会话。目录确认目标已移除后更新界面 |

如果 checkpoint 写入失败而业务侧已经提交取消，本次删除返回收尾失败。业务状态已是终态，旧审批仍由现有终态检查拦截。用户重新确认后，按最新活动集合重新检查，已经取消的 Run 按历史读取。已有 checkpoint 差异沿用现有一致性核对报告。

## 5. 前端落点与交互

1. **入口。** 建议放在预览页的操作区，内置项隐藏，当前默认项显示已有的切换提示。允许从筛选结果中打开已停用的自建智能体并删除。
2. **确认。** 复用共享确认弹层和按钮，显示目标名称及两条影响提示「历史会话可以继续阅读」「等待审批的任务会被取消」。取消或按 Esc 关闭确认。提交中防止重复操作。按下确认时使用用户确认的身份与目录版本，过期则要求刷新核对。[Overlay](../../../frontend/src/components/Overlay.tsx)
3. **请求与反馈。** 增加 `deleteAgent`，复用现有的提交、刷新与核实机制。运行中被拒显示后端原因。请求结果不明时提供重读入口，重读仍可见该项时才允许重新确认。提交成功与刷新失败分别反馈。[BackendSession](../../../frontend/src/backend-client.ts)、[useAgentActions](../../../frontend/src/components/agents/useAgentActions.ts)
4. **预览与新会话菜单。** 刷新后若当前选中项已移除，建议切回现有默认项，无默认时显示空预览。菜单打开时已有重新读目录的机制，验证已删除项从选择列表移除。旧菜单或缓存发出的请求仍由后端检查。
5. **历史会话。** 将已确认删除的 `agent_id` 交给会话状态更新当前已加载的关联会话，并触发既有查询刷新。验证当前会话位于分页后段时也能显示名称和「已删除」，关闭发送及审批继续。后台刷新的旧响应应保留已确认的删除状态。未加载会话随后按正常分页读取投影。已有消息和运行详情继续可查看。

样式沿用 [UI 调整记录](../../../design/智能体UI调整记录.md)与现有 StyleX 主题。审批、聊天消息显示和历史读取继续复用现有界面。

## 6. 开发顺序与验收

| 顺序 | 开发内容 | 该步骤完成时应能验证 |
| --- | --- | --- |
| 1 | 接入配置软删除、保护条件和 DELETE 契约 | 无活动 Run 的自建项删除后仍有历史。内置、默认、版本冲突、缺少目标的请求返回预期结果 |
| 2 | 在 `RunService` 接入按智能体查询活动 Run，与删除共享接收协调 | `running` 或混合状态整体拒绝。删除与创建、发送、审批、设置默认按提交先后得出一致结果 |
| 3 | 通过 `RunService` 接入待审批取消及故障处理 | 跨会话的待审批 Run 全部失效，固定子任务审批按根 Run 取消。提交失败对外报告真实状态 |
| 4 | 接入预览确认、目录刷新和会话只读交互 | 确认、取消、拒绝、未知结果核实、历史阅读与重新开聊都能用界面操作 |
| 5 | 完成专项和相关回归 | 使用真实 Runtime、配置文件、SQLite 与 checkpoint 覆盖并发、重启与副作用，并核对 DOM 及相关构建 |

前三步构成完整的后端删除行为。完成并发协调和待审批取消后，再开放删除入口供前端接入。

### 公开入口的关键验证

- **保护与历史。** 对内置、自建默认、已停用自建项分别执行删除。检查默认项的待审批仍在。对有完成、失败、取消记录的自建项删除并重启，验证目录、会话、消息和运行事件，验证同名重建使用新 ID，旧会话无法新发送或换绑。
- **等待审批。** 建至少两个归属同一智能体的暂停会话，再加一条其他智能体的暂停会话。删除后检查目标 Run 全部 `cancelled`、各只有一次 `approval_invalidated`，其他智能体的审批仍有效。覆盖固定子智能体暂停，确认根 Run 取消后原审批提交被拒，模型与工具副作用没有新增。
- **竞争时序。** 用事件屏障控制发送、审批继续、删除、默认切换和显式取消，覆盖双方先提交。让已接收的 Run 停在装配阶段，验证删除在检查时读到 `running` 即拒绝。让同一类发送在删除检查前进入终态或 `interrupted`，验证删除按检查时的状态处理。覆盖「同智能体一个运行中、另一个待审批」，证明任何取消提交都没有提前发生。再验证删除与新建会话及应用关闭的顺序。
- **写入故障。** 分别注入业务取消事务失败、checkpoint 写入失败、配置替换失败，依据独立提交结果检查状态。模拟工具库在取消期间提交并改变版本，检查工具库写入仍在且删除未生效。模拟重复请求和响应丢失，检查事件与工具副作用不重复。读取核实过程中，使用公开 Run 与事件查询区分存储结果和网络结果。
- **页面。** 覆盖取消确认不提交、确认只发送一次、运行中明确拒绝、默认／内置保护、成功后预览回退、菜单不再列出该项、结果不明时重读、历史会话禁用发送和审批。覆盖已加载但在首屏列表之外的会话与迟到列表响应。

后端可沿用 [AgentApiFixture](../../../tests/agent_management_fixtures.py)、[启停与接收竞争](../../../tests/test_agent_availability_api.py)、[审批配置](../../../tests/test_agent_approval_configuration_api.py)、[取消](../../../tests/test_run_cancel.py)、[固定子智能体](../../../tests/test_fixed_subagents_api.py) 和 [恢复](../../../tests/test_recovery.py) 的测试入口。前端从[管理页 DOM](../../../frontend/tests/agent-management-dom.test.mjs)、[新会话 DOM](../../../frontend/tests/new-conversation-dom.test.mjs)与[会话状态](../../../frontend/tests/conversation-state.test.mjs)补齐验收。实现后按[索引的共同验收约定](../../../.scratch/agent-management/issues/README.md#共同验收约定)执行专项、相关集成回归与必要的完整回归。风险等级按 Runtime 取消、事务与并发归为高风险，最终验证交给约定的轻量测试子 agent。

## 7. 实现入口与扩展交接

- `AgentDeletion.delete_agent()` 由应用生命周期持有，处理请求断线和关停等待。两个查询阶段共用 `RunService.list_active_runs_for_agent()`，按会话 ID 取锁后复核全体活动运行，再通过 `RunService.cancel_run_in_locked_thread()` 复用现有取消。底层查询是以后纳入实际委派参与关系的接入点。当前固定子任务使用所属根 Run 的审批与取消事实。[删除协调](../../../packages/harness/shikigen/runtime/agent_deletion.py)、[RunService](../../../packages/harness/shikigen/runtime/runs.py)
- `AgentService` 在取消前校验全文件版本，并通过 `AgentStore` 在最终原子写入时再次校验。业务取消与 checkpoint 分别提交，取消后文件写入冲突仍返回失败，并提示核实已取消的运行。[配置规则](../../../packages/harness/shikigen/runtime/agents.py)、[HTTP 入口](../../../app/routes/agents.py)
- 界面收到 `204` 或重读目录确认删除后，按稳定 ID 更新已加载会话。首次核实仍能读到目标时，待核实身份随当前后端连接保留，切换页面后也能继续核对。核实时重新读取选中会话的相关运行与审批事实。`POST /api/threads` 继续只返回 `thread_id`。创建后刷新列表，选中会话通过 `GET /api/threads/{thread_id}` 独立读取实际归属。欢迎页首发在详情核实后提交，目标已删除或详情读取失败时保留草稿。[智能体预览](../../../frontend/src/components/agents/AgentsWorkspace.tsx)、[会话状态](../../../frontend/src/conversation-state.ts)、[会话详情接口](../../../app/routes/thread.py)
- 列表项和单条详情共用 `ThreadDetail`，两处需要不同字段时再拆分读取类型。[会话读取契约](../../../packages/harness/shikigen/contracts/threads.py)
- 新增 API 验收覆盖运行接收边界、主与子审批、重启、独立存储故障、工具库版本冲突与响应断开。界面验收覆盖确认、保护、失败核实和分页历史。[删除 API 测试](../../../tests/test_agent_deletion_api.py)、[管理页 DOM](../../../frontend/tests/agent-management-dom.test.mjs)、[会话测试](../../../frontend/tests/conversation-state.test.mjs)
