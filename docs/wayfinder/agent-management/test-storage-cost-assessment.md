# 智能体测试临时存储：改动成本评估

日期：2026-11-01。用途：回应用户对测试历史仅内存保存的成本询问，支持[智能体配置决策](tickets/003-agent-configuration.md)。仅静态阅读代码与官方存储文档，没有实施、运行产品测试或操作 Git；以下是工程量判断，不是已经验证的实现方案。

主 agent 已完成本次关键代码路径核对；另行请求的辅助只读复核因工作区额度不足未完成，不计作已完成的交叉验证。

后续选择：用户已明确采用私有内存 SQLite＋内存 checkpoint。权威规则见[配置决议](tickets/003-agent-configuration.resolution.md)。以下保留原先两条路线的成本比较，完全无 SQL 路线作为未采用的对照。

## 原始结论与估算口径

按“测试历史完全不经过数据库”的字面要求，属于**中等改动**：可以复用 Agent Loop、工具、流式事件、checkpoint 暂停和用量采集，新增面向临时测试的状态与生命周期管理。无需重写整个 Harness，但也不是把 checkpoint 改成 memory 就完成。

智能体测试目前尚未实现。测试抽屉、草稿配置传入、每轮配置选择和测试 API，无论存储方式都需要建设；不能把这些共同成本全部归到“不写数据库”上。真正额外的成本，是现有产品运行管理依赖 ChatStore 的事务、事件和运行记录，严格纯内存时需要另一种状态保存及收尾方式。

本评估按改动区域和验证风险分级，不给出未经原型验证的精确工期。若继续学习和自行实现，拆成“测试运行与状态”“编辑器生命周期”“专项验证”三个可独立检查的阶段更容易控制范围。

## 两种可行路线

| 路线 | 数据放在哪里 | 可复用程度与相对成本 | 后续选择 |
| --- | --- | --- | --- |
| 完全无 SQL 的测试服务 | InMemorySaver + Python 内存中的测试消息、运行状态、审批和用量 | 中等：复用底层执行，但需补测试状态编排 | 原始评估基线，未采用 |
| 私有内存 SQLite | InMemorySaver + 每个测试编辑器所属的 SQLite `:memory:` 连接 | 较低：能复用更多现有 ChatStore、事务与运行服务 | 用户已选择；测试不落盘、不进入正式聊天数据库 |

SQLite 官方说明，精确的 `:memory:` 名称创建仅内存的独立数据库，关闭连接即消失；前面加路径会改变其含义。空文件名对应临时文件，不能拿它替代纯内存连接。[SQLite In-Memory Databases](https://www.sqlite.org/inmemorydb.html)

对未采用的完全无 SQL 路线，也不建议为本期单独造一个完整、通用且同时支持所有正式会话能力的 MemoryChatStore。当前需求没有跨重启恢复、测试历史列表或多会话分页；若未来确有多个无数据库消费者，再评估统一存储接口。

## 已选路线的主要改动

- 新增私有内存连接的 ChatStore 创建入口，复用现有 schema 与事务；与正式数据库路径、文件锁及 WAL 的打开假设分开。
- 测试拥有自己的内存 checkpoint、存储连接和运行资源，复用现有运行服务及事件协议；共享模型／工具基础设施时明确所有权。
- 新增测试 API 寻址和编辑器所属前端状态，输入与审批草稿不写前端持久化存储。
- 结束测试时先停止并回收所属执行，再关闭私有连接、释放 checkpoint 与订阅；抽屉收起期间保留状态。
- 补充不落盘、不进入正式会话、关闭后不恢复，以及审批／取消／迟到事件的验证。窗口叉号与离开页面结束测试、收起抽屉与最小化保留测试的规则已在配置决议确认，需按此验证。

这条路线减少了新增状态存储与事务逻辑，整体比完全无 SQL 路线更省改动；测试接入与资源清理仍需要建设，尚未进行实现验证。

## 未采用的完全无 SQL 路线：原始改动比较

| 改动区域 | 建议落点／可复用部分 | 本项成本 |
| --- | --- | --- |
| 模型上下文 | 测试显式使用独立 InMemorySaver；同一测试多轮复用，结束编辑后释放。现有 checkpoint provider 已支持 memory | 小 |
| 临时测试状态 | 新增编辑器所属的测试服务，内存保存有序消息／事件、当前与已结束运行、待审批和用量；不接正式 ChatStore | 中，主要新增逻辑 |
| 执行与状态衔接 | 复用 execute_agent_loop、RunExecution／Stream、GraphPauseCollector 与 TokenTracker；为测试处理完成、失败、暂停、取消、审批恢复及迟到事件 | 中，正确性重点 |
| 测试 API | 新增测试身份的创建、发送、观察／查询、审批、停止和释放入口，保持测试与正式会话的路由及所有权明确 | 中，测试闭环本来就需要，纯内存增加状态来源适配 |
| 测试前端 | 复用消息、工具调用、审批与用量展示；使用编辑器所属状态控制器，输入和审批草稿采用内存，避免挂到应用级正式会话列表 | 中，界面本来就需要，额外部分是临时状态与清理 |
| 关闭与释放 | 切换、关闭编辑器、重置先停止该测试并等执行收尾，再释放流、订阅、checkpoint 和记录；异常刷新需回收遗留测试资源 | 中，两条路线都需要 |

纯内存并不意味着只有一个聊天消息数组。审批恢复需要准确的暂停位置、决策与当前运行身份；错误／取消要保留已经生成的内容和用量直至本次测试结束；每个测试还要保证运行排他及消息顺序。可以省去持久化和跨重启恢复，不能省去这些已确认的运行行为。

## 支持判断的代码事实

- [checkpoint provider](../../../packages/harness/shikigen/checkpoint/provider.py#L23) 已有 memory 分支；[Runtime 装配](../../../packages/harness/shikigen/runtime/composition.py#L96) 仍独立打开 ChatStore。两者并非一个存储开关。
- [运行事务](../../../packages/harness/shikigen/runtime/runs.py#L66) 与[事件接入](../../../packages/harness/shikigen/runtime/run_events.py#L196) 把运行、消息、审批与事件写入 ChatStore。现有服务依赖事务内的 RunStore／EventStore，尚无可直接替换的纯内存后端。
- [核心执行入口](../../../packages/harness/shikigen/core/loop.py#L27) 接受消息／delta 接入回调并返回 ExecutionOutcome，不直接依赖 ChatStore。它是纯内存测试复用现有 Harness 的主要接缝；旧 run_agent_loop 兼容入口明确禁止新产品编排使用。
- [运行资源](../../../packages/harness/shikigen/core/execution.py#L43)、流、暂停读取与用量采集可继续复用；[取消与 drain](../../../packages/harness/shikigen/runtime/run_execution.py#L279) 表明“收到取消响应”与“执行已经收尾”分开。纯内存服务也要保留这个边界。
- [ChatStore](../../../packages/harness/shikigen/persistence/chat_store.py#L36) 可以接收连接并初始化 schema，为内存 SQLite 提供复用可能；文件路径、WAL 与锁的打开方式仍需适配，不能把 `:memory:` 塞进当前全局文件路径装配后就认为隔离完成。
- [assemble_runtime](../../../packages/harness/shikigen/runtime/composition.py#L55) 会组装应用生命周期及 ToolLibrary；测试结束只能清理其所属资源，不能关闭共享工具服务或整套正式 Runtime。
- [前端会话所有者](../../../frontend/src/useConversations.ts#L15) 挂在应用级，[ConversationStore](../../../frontend/src/conversation-state.ts#L151) 默认建立输入、审批与标题草稿存储，[MessageDrafts](../../../frontend/src/message-drafts.ts#L26) 默认使用 localStorage。测试需要编辑器所属的临时控制器；可复用底层投影和展示组件，但不能直接复用正式会话所有权。

## 容易漏算的窗口与配置边界

当前[窗口关闭处理](../../../frontend/src-tauri/src/desktop.rs#L138)通常将主窗口隐藏到托盘，后端与 WebView 并未退出。真正退出另走 request_exit。因此，如果“关闭应用”也包括点窗口叉号，就需要显式测试清理通知；不能只依赖进程退出，也不能把最小化或任何不可见状态都等同于关闭。

测试开始后修改草稿、下一轮使用新草稿的规则以[配置决议](tickets/003-agent-configuration.resolution.md)为准；日常会话的配置生效与审批恢复规则则以[会话生命周期决议](tickets/004-conversation-lifecycle.resolution.md)为准，不能沿用本评估早期关于保留旧配置的假设。当前 RunService 与恢复协调器持有固定 Agent，未来选择／装配需要按各自执行入口解析，不能只替换一个全局 Agent 引用。这是共同接入成本，不是内存存储额外产生的要求。

“只清测试历史”不包括删除真实工具生成的文件或撤销已完成的外部操作；此类工具结果的副作用不随内存状态释放而消失。

## 实现时应验证什么

不在本轮执行，未来至少覆盖：

- 多轮测试保留上下文，下一轮采用当前草稿，配置来源与生效边界按配置决议核对；日常会话另按会话生命周期决议验证，不能混用草稿与已保存配置。
- 完成、错误、取消与审批恢复正常，事件有序且无重复，已报告用量可见。
- 切换／关闭／重置后从空白测试开始；仅收起抽屉仍能继续；迟到事件不写回新测试。
- 测试记录未进入正式会话、磁盘数据库文件或前端持久化草稿；已选方案的私有连接不被文件路径装配改写，关闭后该测试数据库不再可用。
- 正式会话仍能运行与恢复；关闭测试不会停止正式会话或共享工具服务。
- 正常编辑器关闭、窗口隐藏到托盘、真正退出、刷新／失联的资源清理按最终确认的产品规则分别验收。

可参考已有[审批恢复测试](../../../tests/test_approval_resume.py)、[取消测试](../../../tests/test_run_cancel.py)、[观察流测试](../../../tests/test_run_observation.py)、[用量测试](../../../tests/test_run_usage.py)。这些测试提供场景和确定性模型，不能因它们已有通过历史就认为新测试服务已验证。

## 后续选择与未定事项

2026-11-01 用户选择私有内存 SQLite＋内存 checkpoint，并在后续配置讨论确认结束测试、固定子任务约束和保存校验规则，详见配置决议。日常会话生命周期与[最终布局](tickets/005-layout-stitch-handoff.resolution.md)也已确认，[Stitch 输入](stitch-design-brief.md)已整理，地图已结案。以上均为规划结果，未实施产品代码或运行产品测试。
