# LangGraph 子 Agent 工具审批的暂停与恢复

> **调查日期**：2026-11-16  
> **调查范围**：同一次父执行中等待子 Agent 执行完毕的 `agent-as-tool` 调用模式；不涵盖脱离父生命周期的独立后台任务或长期子会话。  
> **当前安装版本**：`langchain 1.3.14`、`langchain-core 1.5.1`、`langgraph 1.2.9`、`langgraph-checkpoint 4.1.1`、`langgraph-prebuilt 1.1.0`。  
> *注：LangChain 官方文档采用滚动发布机制，新版文档中出现的特性不能直接假设在当前已安装的版本中可用。*

本文使用三种标记区分信息来源与结论深度：
- **【官方机制】**：来自 LangChain / LangGraph 官方文档及接口规范的明确说明。
- **【源码核对】**：静态阅读当前环境已安装依赖包源码及本项目实现得出的事实。
- **【项目建议】**：结合本项目架构与契约要求制定的设计规范与落地建议。

---

## 1. 官方推荐的主路径

### 【官方机制】
LangGraph 官方在 [Personal assistant 教程第 6 节（Human-in-the-loop review）](https://docs.langchain.com/oss/python/langchain/multi-agent/subagents-personal-assistant#6-add-human-in-the-loop-review) 中给出了处理子 Agent 审批的标准拓扑结构：
1. **工具函数桥接**：专家子 Agent 封装为一个普通的 Tool 函数；父图中的工具调用节点直接等待该工具执行并获取结果。
2. **就地安装 HITL**：在真正执行敏感操作的子 Agent 上挂载 `HumanInTheLoopMiddleware`。
3. **顶层统一持有持久化**：仅顶层的 Supervisor / Lead Agent 显式注入 checkpointer；子 Agent 保持默认配置（即 `checkpointer=None`）。
4. **顶层收集中断**：父图执行在顶层事件流中捕获冒泡上来的各个 `Interrupt` 对象，并根据每个 `Interrupt.id` 构建审批响应映射。
5. **顶层统一下发恢复**：人工审批完成后，依然在顶层通过 `Command(resume=响应映射)` 沿同一个 thread 继续恢复执行。

该模式原生支持“子 Agent 敏感工具待审批 → 父执行整体挂起 → 用户在顶层审批 → 子 Agent 原位置继续”，应用层无需自行发明中断消息转发协议。

### 【源码核对】
官方教程中的子图实例是预先静态创建的；它并没有直接验证“在工具函数内部每次动态实例化任意子图”在图结构变更或进程重启后能否无缝恢复。

### 【项目建议】
- 保持本项目由 `task` 工具等待子执行的整体分工，不盲目自建中间中断转发协议。
- 首要工作是补齐子 Agent 层的审批策略、稳定工具身份与精确暂停采集契约。
- 除非后续对子图状态的可视化查看有强烈的结构化需求，否则不必为了“看起来更像图”而强行把工具拆解成顶层的显式节点。

---

## 2. 根 Checkpointer 与子 Checkpointer 的语义

### 【官方机制】
根据 [LangGraph 子图持久化规范（Subgraph persistence）](https://docs.langchain.com/oss/python/langgraph/use-subgraphs#subgraph-persistence)，子图根据配置有三种持久化模式，且子图持久化的前提是**父图必须配置实际的 checkpointer**：

| 子图配置 | 状态持久化范围 | 审批中断（HITL）支持 | 在本项目中的定位 |
| --- | --- | --- | --- |
| **省略或 `None`**（默认） | 单次调用完全隔离，执行期间**自动继承**父图的 checkpointer。 | **完全支持** | **推荐模式**：完全契合本项目的一次性独立子任务。 |
| **`True`** | 同一个 thread 下，子图的状态跨多次调用依然持久保留。 | 支持 | 仅在确实需要子 Agent 拥有跨轮记忆时考虑；若同一节点并发多次调用容易产生状态竞争。 |
| **`False`** | 完全不保存任何 checkpoint。 | **不支持** | 无法支持审批暂停与恢复，禁止在敏感执行中使用。 |

### 【源码核对】
- 在 `create_agent` 中，默认参数为 `checkpointer=None`，该参数最终透传至图的 `compile` 环节。
- 在当前安装的 `langgraph/pregel/main.py:2579–2586`（`Pregel._defaults`）中，系统会先检查是否显式配置了 `False`；如果未显式禁用，子图会自动采用父图执行配置中的 `CONFIG_KEY_CHECKPOINTER`。
- 同时，`checkpointer=True` 严禁直接作为根图的独立参数。
- **结论**：“子 Agent 构造时没有传 checkpointer”并不等同于“子 Agent 没有任何持久化能力”，它默认会在父图上下文内自动继承父级存储。

### 【项目建议】
子任务的图工厂继续保留默认的 `checkpointer=None`，由根图提供项目既有的持久化 checkpointer。严禁为了启用子图审批而将参数硬改成 `True`，也严禁给子执行单独伪造一个独立的 thread 或开辟一套独立的根存储。

---

## 3. 中断如何穿透工具与父图

### 【官方机制】
- 当代码触发 `interrupt()` 且当前未收到对应决策时，会抛出控制流异常 `GraphInterrupt`。
- `GraphInterrupt` 继承自 `GraphBubbleUp`，代表一种框架内部的挂起信号而非普通运行异常，应用层绝不能将其捕获为常规错误。参考 [interrupt 文档](https://reference.langchain.com/python/langgraph/types/interrupt) 与 [GraphInterrupt 参考](https://reference.langchain.com/python/langgraph/errors/GraphInterrupt)。

### 【源码核对】
- 在 `langgraph/prebuilt/tool_node.py:1120–1130` 中，异步工具执行逻辑显式声明了 `except GraphBubbleUp: raise`，其官方注释明确覆盖了三种场景：工具本身中断、graph-as-tool 中断以及中间嵌套子图中断。
- 在 `langgraph/pregel/_loop.py:1336` 处，只有根执行层才会捕获并抑制 `GraphInterrupt` 将其转为挂起状态；嵌套执行层则会继续向外层冒泡。
- 在本项目中，[ToolErrorHandlingMiddleware](../../packages/harness/shikigen/middleware/tool_error_handling_middleware.py) 已显式放行 `GraphBubbleUp`，完全符合此机制。

### 【项目建议】
必须确保子审批的中断控制流能够一路原生透传到根图。严禁在子工具层将其捕获并包装成“待审批”文本、严禁伪造成失败的 `ToolMessage`，也绝不能将其当作工具执行异常记录。

---

## 4. 普通调用/流式输出与本项目 v3 事件流的差异

### 【官方机制】
- 传统的 `invoke` 模式通过返回结构中的 `__interrupt__` 字段暴露挂起状态；
- 普通的 `stream` / `astream` 输出格式高度依赖 `stream_mode` 配置和具体版本，无法直接用固定协议进行结构化反解。
- v3 版本的事件流（Event Streaming）提供了 `interrupts`、`interrupted`、`output` 以及 `subgraphs` 等维度的完整投影，能够通过 `method`、`params.namespace`、`params.data` 等标准协议事件消费状态。参考 [Event streaming 官方指南](https://docs.langchain.com/oss/python/langgraph/event-streaming)。

### 【源码核对】
- 本项目的 [execute_agent_loop](../../packages/harness/shikigen/core/loop.py) 使用了 `agent.astream_events(..., version="v3", transformers=[CheckpointsTransformer])`，在流式消费过程中持续记录根 checkpoint 并在流结束后判定状态。
- 在当前安装的 `langgraph/stream/run_stream.py:531/543` 中，异步环境下判断中断必须调用异步方法 `await stream.interrupted()` 和 `await stream.interrupts()`，不能照抄同步文档中的属性读取形式（如 `stream.interrupts`）。该版本的 v3 接口在当前 SDK 中仍标记为 experimental。

### 【项目建议】
若后续需要引入顶层 v3 interrupts 作为收集器的辅助来源，必须严格按照当前安装版本的异步接口调用，并结合精确根 checkpoint 做一致性比对。不能仅凭“流已结束”就断定执行成功，必须严格区分正常完成、中断挂起与执行报错。

---

## 5. 恢复入口、多中断识别与动作顺序

### 【官方机制】
- 从中断中恢复时，必须提供原图的 checkpointer 和相同的 `thread_id`。
- 当图存在多个并行分支同时挂起时，恢复输入必须通过 `Interrupt.id` 作为 Key 进行精准匹配；若单个节点内部连续调用了多次 `interrupt()`，则依赖稳定的触发顺序完成匹配。参考 [Handling multiple interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts#handling-multiple-interrupts)。

### 【源码核对】
- 本项目的 [resume_run](../../packages/harness/shikigen/runtime/runs.py) 向根图提交 `Command(resume=accepted.resume)`；
- [loop.py](../../packages/harness/shikigen/core/loop.py) 进一步强制要求根 `checkpoint_ns=""` 和精确的 Checkpoint 坐标；
- [recovery.py](../../packages/harness/shikigen/runtime/recovery.py) 在执行恢复前，会重新装配执行图，核验审批内容、图签名、工具绑定与 Checkpoint 的完全一致。这比官方的基础示例具备更强的健壮性约束。
- 本项目采用批处理 HITL 协议：外层结构为 `interrupt_id -> {decisions: [...]}`，内层的决策列表必须与请求中的 `action_requests` 严格一对一且顺序一致。

### 【项目建议】
必须严格基于“回答当前待审批的精确 ID 集合”进行业务校验。严禁使用工具名称或外层 `task` 的 tool_call_id 代替 `Interrupt.id`，因为在并发执行中，同名工具可能会出现在多个不同的子执行上下文中。

---

## 6. 恢复执行时的代码重入点

### 【官方机制】
根据 [官方函数式子图恢复指南](https://docs.langchain.com/oss/python/langgraph/interrupts#using-with-subgraphs-called-as-functions)：
- 恢复执行并非从 `interrupt()` 的下一行代码像协程一样恢复 Python 调用栈，而是**从当前暂停节点函数的开头重新进入**。
- 如果是外层节点函数内部调用了子图，外层节点函数会从头重新执行；进入子图后，子图再从其内部挂起的节点开头重新进入。

### 【源码核对】
- 在 `langgraph/pregel/_loop.py:883–892` 中，底层会通过父级配置中的 `resuming` 标记识别嵌套恢复过程。
- 在本项目中，`task` 工具内的子智能体组装逻辑位于 `sub_agent.ainvoke()` 之前，这意味着外层重入时会重新执行这一装配逻辑。
- 这并不意味着“子智能体之前执行过的所有模型推理和工具都必须重跑”，原生的 Checkpoint 会跳过已完成的历史步骤，恢复子图已持久化的进度。

### 【项目建议】
- **幂等性原则**：将图工厂装配及进入暂停前的准备逻辑设计为完全幂等的安全重入区域。
- **副作用后置**：非幂等的业务副作用（如写入真实数据库、发送网络通知）必须放在审批决策通过之后执行，或者拆分为具备业务幂等键的独立阶段。绝不能在触发暂停前执行一次性外部写入并假定它永远只跑一次。

---

## 7. 能冒泡中断，不等于能静态递归查看子状态

### 【官方机制】
[LangGraph 查看子图状态规范（View subgraph state）](https://docs.langchain.com/oss/python/langgraph/use-subgraphs#view-subgraph-state) 明确指出两者的差异：
- 中断传播依赖的是运行时的异常冒泡机制；
- 递归查看子图状态（`subgraphs=True`）则要求框架能够**静态发现子图结构**。

| 接入方式 | 状态通信机制 | 能否通过 `aget_state(subgraphs=True)` 展开 |
| --- | --- | --- |
| 显式子图节点（`builder.add_node("sub", sub_graph)`） | 共享父图声明的状态通道 | **完全支持**（图结构中明确登记了子图） |
| 节点内部调用预先编译好的固定子图 | 包装函数映射输入与输出 | **支持**（框架能够静态解析到引用） |
| `ToolNode -> tool -> 动态创建 -> ainvoke`（当前方案） | 工具函数内部传参并等待返回值 | **无法静态展开**（框架无法提前感知动态工厂构建的图） |

### 【源码核对】
- 在 `Pregel.get_subgraphs` 中，框架只遍历已注册在节点上的 `subgraphs` 属性；
- 本项目最初的 [GraphPauseCollector](../../packages/harness/shikigen/core/graph_pause.py) 依赖 `aget_state(..., subgraphs=True)` 展开 `task.state`。对于通过工具函数调用的间接子图，父级 `messages` 记录的是 `task` 调用，而实际发生审批的动作（如 `bash/write_file`）则存在于未被展开的子 Checkpoint 中。

### 【项目建议】
- 必须基于“精确子 checkpoint 坐标 + 父委派调用关系”直接读取子 Checkpoint，完成独立的原动作校验与归属确认，**不要强依赖 `aget_state(subgraphs=True)` 的静态展开能力**。
- 也不能因为这一机制差异，就轻率地断言官方 agent-as-tool 方案不可行或必须重构为笨拙的显式单体图节点。

---

## 8. 区分状态、RunnableConfig、Callbacks 与业务 Context

### 【官方机制】
- 子 Agent 的输入消息由工具函数明确传入，默认**不会自动复制**父图的历史 messages。参考 [Subagent inputs 文档](https://docs.langchain.com/oss/python/langchain/multi-agent/subagents#subagent-inputs)。
- `ToolRuntime.context` 承载单次调用的业务上下文；`RunnableConfig` 则承载 callbacks、tags、configurable 等框架执行配置。参考 [Runtime 参考](https://reference.langchain.com/python/langgraph/runtime/Runtime)。

### 【源码核对】
- 在 `langchain_core/tools/base.py:1185–1196` 中，工具执行时会为子调用设置专属的 callbacks 与 config context。
- 在 `langgraph/pregel/main.py:3310–3325` 中，子 Runtime 会与父 Runtime 深度合并；当子 context 未提供时会自动继承父 context。
- **重要例外**：在 `langgraph/_internal/_config.py:345` 处，如果调用方在子执行中手工显式传入了 `thread_id`、`checkpoint_ns` 等键，框架会直接清空继承自父级的 configurable 链。这意味着手拼相同的 thread ID 反而会**破坏**嵌套执行树的继承关系！

### 【项目建议】
- 充分信赖框架原生的配置透传机制，或者显式透传经过框架封装的完整 `ToolRuntime`；**严禁业务层自行拼接伪造子 checkpoint namespace**。
- 明确子 Agent 的 `AgentRunContext` 契约，在需要时显式通过 `context=runtime.context` 传递。
- 注意：父图挂载的中间件列表不会因为配置传播自动复制给动态创建的子图，子图所需的中间件（HITL、退出清理、错误处理）必须在子工厂中显式装配。

---

## 9. 审批决策类型与严禁擅自改写动作

### 【官方机制】
LangGraph HITL 原生支持四类决策（参考 [HITL decision types](https://docs.langchain.com/oss/python/langchain/human-in-the-loop#interrupt-decision-types)）：
- `approve`：按原参数执行原工具动作；
- `edit`：人工替换参数后执行；
- `reject`：放弃执行该动作，并向模型返回拒绝反馈；
- `respond`：直接使用人工输入的答案代替工具执行结果。

### 【源码核对】
- 滚动更新的 LangChain 已经推出了 `interrupt_mode="per_call"`（要求 `langchain >= 1.4.6`）。
- 本地环境使用的 `1.3.14` 中，`HumanInTheLoopMiddleware.after_model` 属于聚合审批机制，当前不支持 per_call 模式。
- 本项目 [approval.py](../../packages/harness/shikigen/core/approval.py) 仅针对高危工具开放 `approve` / `reject`；`validate_tool_bindings` 明确禁止凭同名重新绑定、禁止自动类型转换或重新生成参数。

### 【项目建议】
- 子 Agent 必须复用这套严格的安全校验策略，仅开放 `approve` 与 `reject`。
- 恢复执行时，绝不能让模型重新生成一个“语义相近”的命令，也不能自动修复已失效的参数；只要原动作与新环境不兼容，坚决拒绝恢复。
- 仅仅审批外层的 `task(description)` 无法替代对内部实际命令（如 `bash` 命令、文件写操作）的审查，审批必须下沉到具体工具粒度。

---

## 10. 动态工厂的边界与验证核准点

### 【源码核对】
动态工厂 `_create_subagent(agent_type)` 是在 `task` 执行时按需调用的。根图的 `graph_signature` 仅仅是对根图节点和边的结构摘要，无法直接证明动态创建的内部子图未发生过代码级别的结构变更。Checkpoint 记录的是状态数据，而非任意 Python 函数闭包的绝对快照。

### 【项目建议】
既然保留动态工厂模式，就必须确保：在给定相同配置与输入的前提下，工厂能够稳定重建出完全兼容的子图、工具身份以及审批校验规则。

**关键验收边界清单**：
1. **未授权前零副作用**：子 Agent 触发敏感工具审批时，工具尚未执行，父 Run 状态进入 `interrupted`，审批负载为真实的内部子工具参数。
2. **精确恢复能力**：通过根图 `Command` 携带原 thread 和原精确根 checkpoint 恢复；`approve` 执行原动作，`reject` 正常阻断执行并向模型反馈。
3. **并发调用不串审**：多个子任务并行挂起时，各自的 Interrupt ID 映射及批内动作顺序准确无误。
4. **安全重入**：暂停前的父工具逻辑或子节点重新进入时，不引发重复的外部副作用。
5. **上下文清晰隔离**：业务上下文与监控回调可见且不混淆；空工具配置、普通执行报错绝不被误判为审批挂起。
6. **跨进程重启恢复**：服务进程重启后，无需常驻内存中的旧 Python 对象，依然能依据持久化的精确 checkpoint 成功恢复兼容的子执行。
7. **间接子图归属确认**：在无法展开子图 StateSnapshot 的前提下，收集器依然能凭可信凭证锁定子图归属与中断一致性；在证据不完备时坚决拒绝恢复。

---

## 源码核验索引

- **项目核心实现**：
  - [subagents.py](../../packages/harness/shikigen/core/subagents.py)（子任务委派工具与子图装配）
  - [agent.py](../../packages/harness/shikigen/core/agent.py)（主图工厂与模型解析）
  - [loop.py](../../packages/harness/shikigen/core/loop.py)（流式执行循环与事件监听）
- **审批与恢复核心**：
  - [approval.py](../../packages/harness/shikigen/core/approval.py)（绑定校验与坐标提取）
  - [graph_pause.py](../../packages/harness/shikigen/core/graph_pause.py)（间接子图暂停采集与归属核验）
  - [recovery.py](../../packages/harness/shikigen/runtime/recovery.py)（恢复协调器与签名校验）
  - [runs.py](../../packages/harness/shikigen/runtime/runs.py)（运行实例与恢复下发）
- **依赖库参考定位**：
  - Python 依赖安装于环境 `.venv/Lib/site-packages/`。本文涉及的文件路径及代码行号基于本次调查的固定快照，未来升级 SDK 版本时需重新对照校验。
