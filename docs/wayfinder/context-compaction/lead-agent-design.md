# 主 Agent 自动压缩长会话 · 开发设计

对应首版开发票「主 Agent 自动压缩长会话」。设计依据为[官方摘要中间件接入决议](tickets/003-official-summarization.resolution.md)和[首版开发方案](plan.md)。本文描述拟实现的行为。

## 1. 一次压缩怎样完成

用户继续旧会话时，系统先加载最新 checkpoint 并追加这次用户消息。主 Agent 在每次调用对话模型前检查输入。达到阈值且有可压缩的旧轮次时，系统先生成摘要、保存压缩后的上下文，再调用对话模型。用户可以在运行详情看到压缩结果，在聊天页查阅全部原始消息。

例如，过去有 24 轮普通问答，每轮两条消息。用户发来第 49 条消息，完整输入刚好达到阈值。

| 步骤 | 消息与事件 |
| --- | --- |
| 选择近期原文 | 最近 20 条是第 30～49 条。第 30 条恰好是回答，为了保留完整问答，把第 29 条问题也留下。 |
| 生成摘要 | 追加开始事件。把第 1～28 条交给摘要模型。 |
| 保存结果 | 如果完整请求变小，最新 checkpoint 的 `messages` 变成一条摘要和第 29～49 条原文。业务库仍可读到全部 49 条消息。 |
| 继续回答 | 确认快照写入后追加成功事件。模型收到系统指令、这 22 条消息及工具定义，当前用户问题只出现一次。 |
| 继续使用工具 | 如果模型发起工具调用，等本组结果收齐，再检查输入。仍可压缩更早的轮次，本次 Run 中的消息全部保留。 |

**交付范围。** 本票只压缩当前 Run 之前的完整轮次。同一轮工具链内部的切分和结算校验交给「同一轮长工具链压缩后继续执行」。开关编辑、子图接入、手动按钮分别由后续开发票交付。审批沿用现有签名校验，跨版本和待审批时切换开关的兼容性由项目作者处理。

## 2. 模块分工与执行顺序

```mermaid
sequenceDiagram
    participant R as Runtime
    participant E as 运行事件存储
    participant M as 摘要中间件
    participant C as LangGraph 与 checkpoint
    participant L as 当前模型
    R->>C: 加载会话，追加用户消息或恢复审批
    loop 每次对话模型调用前
        C->>M: abefore_model 读取当前消息
        M->>M: 估算完整输入，选择可压缩的旧轮次
        opt 达到阈值且有安全切点
            M->>R: 开始一次压缩
            R->>E: 提交 started 并广播
            M->>L: 默认摘要提示词，不绑定工具
            L-->>M: 摘要结果
            alt 摘要有效且请求变小
                M-->>C: 返回替换消息列表的更新
                C->>C: 同步写入新 checkpoint
                C->>M: 进入 awrap_model_call
                M->>R: 确认本次摘要已生效
                R->>E: 提交 completed 并广播
            else 生成失败或没有缩小请求
                M->>R: 沿用压缩前的消息列表
                R->>E: 提交 failed 或 unchanged 并广播
            end
        end
        C->>L: 容量允许时调用对话模型
        L-->>C: 最终回答或工具请求
        opt 请求调用工具
            C->>C: 按需审批，执行工具或记录拒绝结果
        end
    end
```

| 模块 | 负责的工作 | 接口与位置 |
| --- | --- | --- |
| Agent 装配 | 传入运行开关、实际模型、有效系统指令、最终工具列表和预算。将摘要中间件放在已有 `LoggingMiddleware` 后，作为最后一个模型调用前钩子。 | [运行配置](../../../packages/harness/shikigen/contracts/agents.py#L105) · [运行装配](../../../packages/harness/shikigen/runtime/agents.py#L217) · [主图工厂](../../../packages/harness/shikigen/core/agent.py#L140) |
| 摘要中间件 | 在 `middleware/summarization_middleware.py` 继承官方类。处理预算、切点、默认摘要调用、结果校验和消息替换。 | `abefore_model` 产生图状态更新，`awrap_model_call` 在调用对话模型前确认保存结果、检查最终容量，然后只调用一次下游处理器。 |
| 执行循环 | 为本次执行传入压缩事件回调，保存本次尚未确认的压缩信息。对装配了摘要中间件的执行图启用同步写入。 | [执行协调](../../../packages/harness/shikigen/runtime/run_execution.py#L221) · [执行循环](../../../packages/harness/shikigen/core/loop.py#L115) · [执行上下文](../../../packages/harness/shikigen/core/context.py#L13) |
| 事件与历史 | 用当前会话和运行身份追加事件，提交后广播。过滤内部摘要，正常记录用户、助手和工具消息。 | [事件写入](../../../packages/harness/shikigen/runtime/run_events.py#L230) · [图消息转换](../../../packages/harness/shikigen/core/graph_events.py#L73) |
| 查询与展示 | HTTP 查询和 SSE 共用事件转换。前端按序号合并，运行详情展示过程与结果。 | [对外事件](../../../app/run_contract.py#L118) · [协议校验](../../../frontend/src/run-protocol.ts#L77) · [运行事件面板](../../../frontend/src/components/RunEvents.tsx#L7) |

### 装配时确定的参数

- 在 `AgentRunConfiguration` 增加默认开启的内部布尔选项 `auto_compaction_enabled`，沿主 Agent 工厂传递。现有调用方省略时沿用默认值。智能体编辑页及配置文件的读写由设置票完成。
- 在工具列表最终确定后再计算固定开销，包括启用委派时加入的 `task`。自动压缩关闭或模型容量未知时省略摘要中间件。已有摘要仍随图消息加载，业务消息过滤始终生效。
- 让执行循环明确知道本次执行是否需要同步 checkpoint。建议在 `RunAgentAssembly` 上记录是否启用了自动压缩，启动与审批继续都把这个决定传入执行循环。使用 `durability="sync"` 会等待这次图执行的各步写入完成，需在工具轮验收时观察耗时。
- 在整个流程中复用当前 Run 对会话的占用。事件沿用已有短事务，等待模型时释放业务库写锁。通过 `AgentRunContext` 传入本次执行的压缩记录器，压缩进度仅保存在本次调用中，避免多个会话共用图实例时互相覆盖。

## 3. 消息怎样选，摘要怎样验

### 预算

已知总窗口时，先扣除本次有效输出额度。若供应商另有独立输入上限，取两者中较小的值。只提供输入上限时按供应商字段语义处理，避免重复预留。优先读取本次请求或模型显式设置的输出额度，其次使用已确认的供应商默认值。自定义路由无法确认有效容量时跳过自动压缩。

例如有效输入预算为 100,000 token，系统指令和工具定义合计约 6,000 token。消息列表达到 74,000 token 时，完整输入正好为 80,000 token，符合触发条件。已有摘要已经在消息列表中，计数一次即可。

- 统一用 `count_tokens_approximately` 估算系统消息、图消息和工具定义。压缩前后使用同一算法，估算时跳过消息替换指令。按本次完整输入估算值判断是否达到 80%。官方还可能根据上次模型报告的总用量触发，项目在进入官方生成流程前先检查本次估算值。
- 优先判断必须保留的当前 Run 与固定开销是否已经超限。若它们单独就超限，本票直接报告上下文超限。若可通过压缩旧轮次腾出空间，先尝试压缩，再检查最终请求。若新快照已保存但仍然超限，压缩记成功，对话请求按超限处理。超过触发线但仍在窗口内的有效请求可以发送。

### 原文和切点

1. 从后向前找到最后一条真实用户消息，排除 `lc_source="summarization"` 的内部消息。从这里到列表末尾是当前 Run 的原文。审批恢复沿用同一条用户消息。无法可靠识别时跳过本次压缩。
2. 用官方 `keep=("messages", 20)` 选择近期原文，沿用工具配对规则。保留区间最迟从当前用户消息开始。若切点位于旧轮次中间，向前移动到该轮的用户消息处。保留原生消息对象及其 ID。
3. 切点之前至少要有一轮新纳入的完整旧对话。只有旧摘要、消息不足或工具组未闭合时，跳过压缩。这样可避免同一个大工具结果反复触发对同一份摘要的总结。
4. 把已有摘要和选中的旧轮次交给官方摘要生成器。复用当前模型、默认 `summary_prompt`、默认 `summarizer`、工具配对及内部重试。`trim_tokens_to_summarize=None` 关闭预先裁剪。官方遇到上下文超限时仍可能删去输入中段重试。建议首次实现给整个摘要生成过程设 120 秒超时，包含内部重试，后续按实测调整。

### 与官方中间件的分工

建议在子类的 `abefore_model` 里组织上面四步，复用锁定版本的 `_determine_cutoff_index`、`_acreate_summary` 和 `_build_new_messages`。这些内部方法只在子类中使用。候选通过检查后，按官方机制返回清空旧消息、加入摘要消息和保留原文的更新。把这三处调用纳入升级回归。 [LangChain 1.5.3 实现](https://github.com/langchain-ai/langchain/blob/langchain%3D%3D1.5.3/libs/langchain_v1/langchain/agents/middleware/summarization.py)

- **空白与截断。** 在官方函数添加摘要前缀前检查原始摘要文本。官方默认生成方法只返回文本。用本次执行的模型回调根据 `lc_source="summarization"` 标记识别摘要调用，按回调的调用 ID 关联结束结果，读取最终响应的 `finish_reason`。明确返回 `length` 时按截断处理。元数据缺失时按可见文本和估算值判断。回调只看结果标记，用量仍由 `TokenTracker` 统一累计。
- **压缩效果。** 比较“原始完整输入”和“摘要加保留原文后的完整输入”。后者更小才采用。无效摘要和没有缩小输入的结果分别记为失败和未采用。保持系统指令的位置，当前用户原文只出现一次。
- **聊天隔离。** 沿用官方内部调用过滤。图状态中的摘要也是一条 `HumanMessage`，在 `GraphEventAdapter.messages` 调用 `message_content` 之前检查其元数据并跳过。用户手写相同的摘要前缀仍是正常聊天。重启加载和关闭开关后也应用同一过滤规则。

## 4. 保存、记录与异常处理

### 何时算压缩成功

中间件返回消息更新时，LangGraph 还要执行保存操作。将本次 `compaction_id`、候选摘要消息 ID 和前后估算量暂存在执行上下文。用唯一的消息 ID 标识这条摘要，沿用官方的 `lc_source` 标记。同步持久化后进入 `awrap_model_call`，确认当前图消息中包含本次候选摘要，再追加成功事件并清理本次临时记录。后续对话模型失败时，已保存的摘要仍可用。

在 `_execute` 内为当前运行绑定 `RunEventIngestor.append_event`，经执行循环传给中间件。每次开始调用摘要模型前先追加开始事件。执行循环因保存错误或取消提前结束，且仍有待确认记录时，在 Run 结算前检查一次最新根快照。已保存本次摘要则记成功，否则记录保存失败或取消。读取失败时按存储错误处理，保留原始运行错误。复用当前运行的取消机制，取消信号继续向外传递。

### 事件契约

沿用 `run_events` 表，新增 `compaction` 分类。开始事件与结果事件共用 `compaction_id`，事件键分别采用 `compaction:<id>:started` 和 `compaction:<id>:result`。官方重试共用同一次流程。阈值检查和找不到安全切点时都不写压缩事件。

| 持久事件类型 | 公开 event_type | payload 中的业务字段 | 运行详情 |
| --- | --- | --- | --- |
| `compaction_started` | `started` | `compaction_id`、`tokens_before` | 开始压缩上下文 |
| `compaction_completed` | `completed` | `compaction_id`、`tokens_before`、`tokens_after` | 压缩完成，展示前后估算量 |
| `compaction_unchanged` | `unchanged` | 同上，附 `reason` | 压缩后输入没有变小，沿用原上下文 |
| `compaction_failed` | `failed` | `compaction_id`、`tokens_before`、`reason` | 显示超时、空白、截断、模型调用失败、保存失败或取消 |

`tokens_before` 和 `tokens_after` 都是输入估算量。`reason` 使用可展示的简短原因，避免带入模型输入、摘要正文和供应商原始异常。内部类型映射到公开短名称的方式与现有审批事件一致。沿用现有的 `seq`、`created_at` 和 SSE `event` 信封。

- 扩展 [DurableEvent](../../../packages/harness/shikigen/contracts/events.py#L93) 的分类、载荷及类型匹配校验。HTTP 查询和 SSE 仍共用 `project_run_event`。运行详情支持按 `seq` 重放，前端同时扩展 [RunEvent 类型](../../../frontend/src/backend-client.ts#L123)和协议校验。压缩事件只出现在运行事件列表，聊天消息保持原样。
- 摘要生成失败、未采用或超时，且原输入在容量内时，继续本次对话。同步保存失败时阻止对话模型请求，由现有运行错误流程收尾。业务事件写入失败沿用 Runtime 的存储错误路径。两次数据库写入独立提交，进程突然退出时可能只留下开始事件，本地首版不增加后台补偿任务。
- 本票始终保留当前 Run 的全部原文，继续使用现有[运行一致性校验](../../../packages/harness/shikigen/runtime/run_consistency.py#L46)。用量沿用现有回调，计入供应商实际报告的调用，包括生成了摘要但最终未采用的情况。事件中的估算值仅供展示。

## 5. 开发顺序与完成条件

| 顺序 | 开发内容 | 完成标志 |
| --- | --- | --- |
| 一 | 确定消息保留逻辑、预算计算和摘要结果检查 | 用小窗口模型替身验证低于、等于和超过阈值，旧轮次完整切分、只有当前轮、并行工具、无安全切点以及旧摘要重复出现的情况。 |
| 二 | 先接通事件契约、事件写入和前端展示 | 同一组开始与结果事件通过实时 SSE、断线重放和 HTTP 查询得到相同信息。前端可显示四类事件，原有运行状态和审批展示正常。 |
| 三 | 接入主图、同步写入与历史过滤 | 从聊天入口发送旧会话消息。用第二条 SQLite 连接在对话模型执行前读到压缩后的消息列表，历史可读完整原文。摘要正文在流式预览、已提交消息和事件中均不可见。 |
| 四 | 验证失败和恢复 | 覆盖空白、截断、超时、未缩小、超限、保存失败、取消、后续对话失败及重启续发。核对每次压缩的一对事件、实际用量和工具执行次数。 |

建议以 [Agent 工厂](../../../tests/test_agent_factory.py)、[图事件](../../../tests/test_graph_events.py)、[运行事件查询](../../../tests/test_run_event_queries.py)、[运行用量](../../../tests/test_run_usage.py)、[SQLite](../../../tests/test_sqlite_checkpointer.py)、[审批继续](../../../tests/test_approval_resume.py)和[运行事件面板](../../../frontend/tests/run-events.test.mjs)的现有测试为入口。Runtime 与持久化属于高风险改动，产品实现后按[仓库验证规则](../../../AGENTS.md)执行验证。

### 已核对的框架行为

在锁定版本上使用替身模型观察到，官方生成方法会把空白正文包装成带固定前缀的摘要，`finish_reason="length"` 的输出也可能成为下一次请求的摘要。模型回调能看到摘要来源和该结束原因。此前的文件型 SQLite 探针已验证同步写入时序。上述观察用于设计测试，完整的产品入口和异常处理仍需在实现后验收。
