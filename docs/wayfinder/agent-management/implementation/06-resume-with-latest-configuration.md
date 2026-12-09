# 06: 最新配置下的审批恢复

> 本票已完成。正文、验收项与 Comments 保留当时的记录；最终行为以[实施索引](index.md)和[开发指南](../README.md)为入口。

**What to build:** 用户保存智能体配置后，已有待审批运行使用最新已保存配置继续同一个任务；兼容时精确恢复，不兼容时明确失败，临时读取故障允许核实重试，旧动作不会错误执行或在下一条消息重放。

**Blocked by:** [05：工具选择与稳定引用](05-tool-selection-and-stable-references.md)。

**Status:** done

**规格：** [智能体管理与会话接入首版规格](../../../archive/2026-12-09/agent-management/PRD.md)。

**关联用户故事：** 42、43、44、45、46、47、48。

- [x] 新运行与审批继续在各自入口按会话所属智能体读取最新已保存配置，恢复协调器使用同一来源；不保留旧完整配置或旧 Graph 作为恢复方案。
- [x] 取得配置后本执行阶段保持一致，保存不重建常驻运行服务、注册表或存储，也不在正在消费的阶段重新装配。
- [x] 兼容恢复保留原 thread_id、run_id、精确 checkpoint、对话状态及待审批动作身份和参数；新指令用于后续模型调用，不重新生成原工具选择与参数，也不重放已完成动作。
- [x] 审批以稳定工具身份和原动作核对；分别覆盖改名、调用名称被另一工具复用、取消选择、停用、删除、输入 schema 变化及审批动作结构变化，不能把决策用于其他动作。
- [x] 允许空工具集合，审批装配只依赖实际能力；工具缺失或 checkpoint 对应图结构不兼容时不得以补默认工具、换同名工具或绕过审批继续。
- [x] 确认不兼容时，本次运行明确失败、原审批失效，历史保留并显示配置变化原因；下一次发送不会自动执行此前未完成的旧动作。
- [x] 网络或存储暂不可读等可重试故障保留原审批，提供读取核实或重试；启动恢复和查询区分暂不可用、配置不兼容与 checkpoint 损坏，不让历史消息变得不可阅读。
- [x] 对升级前缺少可靠工具身份关联的待审批动作，不能仅凭同名推断恢复；无法证明兼容时明确处理并保留原历史。
- [x] 停用智能体禁止审批继续，保留原待审批状态并允许取消；重新启用后按最新配置校验继续。审批提交与取消竞争时遵守同 Run 排他和已提交事实，不重复接受决策或执行工具。
- [x] 公开 HTTP／SSE 集成覆盖兼容与不兼容恢复、跨重启、临时故障、工具副作用和后续发送；前端正确呈现失效审批、失败运行及可重试状态，并回归已有多动作审批与取消行为。

验收遵循[共同验收约定](../../../archive/2026-12-09/agent-management/task-index.md)；本票完成时即可演示“暂停审批后保存新配置，再继续同一运行或得到可解释的兼容失败”。

## Comments

2026-11-13 独立提交与结束校验验证完成：gpt-6-luna/max 的必要专项最终去重 122 个测试 ID 全部通过，0 跳过。两个长批次遇到 Windows 解释器 access violation，原始栈保留，未完成用例隔离复验通过；未把中断批次记作整批通过。新增真实 SQLite 触发器验证业务失败保留 checkpoint、checkpoint 失败保留 Run，以及正常完成/执行错误后的只读差异报告和模型不重跑。主 agent 定向首轮 HTTP 状态预期失配已按既有 503 契约修正并复验；没有放宽落库或只读断言。13 文件 Ruff/格式、10 产品文件 ty 和差异检查通过。验证证据见独立提交与结束校验（本机 `.scratch/agent-management/verification/independent-checkpoint-20261113.md`）。本轮未进行全库、构建、前端或桌面验收，未操作暂存区或提交。

2026-11-13 用户明确撤回共享事务方案：Run 与 checkpoint 各自保存自己的内容，正常完成、取消和异常结束后只读核对本次 Run 的业务一致性。删除 `_finish_messages_and_checkpoint`、`CheckpointStore` 和 ChatStore 的 checkpoint/after_commit 事务适配。Run 消息收尾仅从自身事件补齐缺失工具结果；checkpoint 使用官方 SDK 独立保存自己的快照，文件 SQLite 写入异常不会牵连业务连接。差异只报告，不互相补写、不回滚已提交内容；新执行前只读保护阻止未处理的旧状态被执行，不承担延迟清理。本评论覆盖下方历史“SQLite 同事务提交、memory 业务提交后发布”的约定。高风险最终验证由 gpt-6-luna/max 执行，范围限 checkpoint、业务事件、取消/失败、审批恢复与 Runtime 直接依赖；本轮未操作暂存区或提交。

2026-11-13 checkpoint 职责拆分验证完成：`gpt-6-luna/max` 执行的专项最终去重 99 个测试 ID 全部通过，0 跳过；首轮环境阻塞、旧夹具失配和旧取消断言的现场均保留，修复后只复验受影响范围。六文件 Ruff／格式、四产品文件 ty 和引用／差异检查通过，主 agent 已核对报告与日志。本轮没有执行全库、构建或前端／桌面验收。

2026-11-13 按用户要求删除 `RunCheckpointFinalizer` 及 `runtime/run_checkpoints.py`，不再装配独立的 checkpoint 收尾对象。`RunEventIngestor.finish_messages` 负责消息核对、工具结果补齐与消息事件写入；`CheckpointStore` 只读写根快照、保留业务通道并清除调度状态；`RunTransitions` 编排并共享外层事务。SQLite 原子提交与内存提交后发布保持不变。增加真实 SDK 专项验证 checkpoint 写入不产生业务事件、未提交不可见、回滚、旧快照与业务状态保留；修正暂停夹具的布尔 checkpointer／缺失快照字段，并将一项旧取消回滚测试更新为已确认的取消意图保留和后台重试契约，保留严格回滚与幂等断言。验证证据见checkpoint 职责拆分（本机 `.scratch/agent-management/verification/checkpoint-separation-20261113.md`）。本轮未操作暂存区或提交，未推进后续票。

2026-11-13 用户撤回上一项直接持有ToolLibrary的调整，恢复ApplicationLifecycle的background_shutdown回调与装配方式，并移除相应新增文档说明；关闭顺序继续先执行协调者、再工具库，finally异常清理保持。仅撤回本项内部依赖整理。

2026-11-13 依用户要求移除ApplicationLifecycle的background_shutdown回调，改为直接持有ToolLibrary；执行协调者shutdown后关闭工具库，finally保留异常路径清理。此为低风险、消费者可查全的内部依赖整理，主agent验证两项现有专项通过（2通过、0失败、0跳过），覆盖Graph收尾先于存储关闭及MCP HTTP工具资源关闭；两文件Ruff、格式、ty与引用检查通过。日志：verification/readonly-store/lifecycle-tools-20261113.stderr.log。本轮未操作暂存区或提交。

2026-11-13 用户统一取消语义：关闭应用时，仍在本地执行的Run也按取消处理。移除RunExecution.is_cancellation_requested与request_run_cancellation，按钮取消和关闭都通过abort_event/request_cancel表达意图。关闭复用取消事务，Graph退出后提交消息、用量、Run状态与checkpoint，再关闭工具库和数据库；收尾不可写时记录错误并回收本地重试任务，保留原数据库状态。已暂停且没有本地执行句柄的审批Run继续按原恢复流程处理。本轮验证见统一取消信号（本机 `.scratch/agent-management/verification/single-abort-shutdown-20261113.md`）。

2026-11-13 统一取消信号验证完成：gpt-6-luna/max执行51个唯一测试ID，最终均通过；首批29项逐项通过但用量测试锁互等导致批次中断，修正纯读查询后补齐；桌面夹具补接delegation_enabled后单项复验通过。11文件Ruff/格式和产品类型检查通过，首次失败与日志已保留。主agent已核对证据；本轮未操作暂存区或提交。

2026-11-13 用户确定配置进一步收敛为 `"storage": {"path": ".shikigen/data/shikigen.db", "type": "sqlite"}`。删除独立的database/checkpointer配置模型，统一为StorageConfig；聊天库、checkpoint和文件占用锁共用storage.path，当前type仅支持sqlite。示例、加载入口与测试夹具同步；memory checkpoint由测试显式注入。此次不修改数据库表或取消事务，按配置契约与直接依赖做专项验证，不重复上一轮广泛回归；记录见配置收敛验证（本机 `.scratch/agent-management/verification/storage-config-20261113.md`）。

2026-11-13 配置修订验证完成：gpt-6-luna/max执行42项定向测试全部通过，0失败、0跳过；26文件格式与产品类型检查通过，Ruff仅保留基线已有超长TODO。主agent已核对日志、真实配置与示例、引用清理及git diff --check。本轮未操作暂存区或提交。

2026-11-12 修订验收完成：终结收尾验证（本机 `.scratch/agent-management/verification/terminal-20261112.md`）记录本轮实现和证据。相关专项去重129项，128通过、1项因Windows符号链接权限不足跳过；格式与类型检查通过，Ruff仅保留HEAD已有超长TODO。SQLite写入失败完整回滚、取消立即补齐工具结果、metadata保留、旧工具不重放与8位置崩溃恢复均已核对。本轮未暂存、未提交，未推进后续票。

2026-11-12 用户修订终结方式：取消时立即完成工具结果、审批失效、Run终态与checkpoint收尾，不将清理推迟到下一次start_run。确认SQLite统一到聊天数据库，保留AsyncSqliteSaver及现有表；配置改用database.path，不再独立配置checkpointer.path。执行中先等待Graph退出，已完成工具结果和外部副作用如实保留，未返回调用补中止结果；执行失败与恢复不兼容使用同一收尾。SQLite同事务提交或回滚，memory在业务提交后同步发布。原Comments中的延迟清理描述由本次修订覆盖。

2026-11-09 用户确认实施第06票，并修订停用语义：与新会话、新运行统一，停用后禁止审批继续；取消仍允许，保留待审批状态，重新启用后再按最新配置校验。该规则覆盖原规格及第04票中“停用仍允许审批继续”的约定。

实施范围：入口读取一份已保存配置用于本阶段装配，启动恢复与审批接收共用身份、原参数、审批规则和 checkpoint 校验；仅保存执行图结构摘要，不保存旧完整配置或旧 Graph。不兼容时事务内提交审批失效与运行失败，临时配置读取故障保留待审批并允许历史阅读；新发送隔离已结束运行的残留任务，保留对话并终结未完成调用。风险为高，验证覆盖公开 HTTP/SSE、真实 SQLite/checkpoint/工具副作用、审批与取消竞争及前端 DOM/状态；最终由 gpt-6-luna/max 执行，报告另附。

2026-11-09 实施完成：上述验收行为已覆盖，验证报告（本机 `.scratch/agent-management/verification/06-final/report.md`）和两轴审查（本机 `.scratch/agent-management/verification/06-final/review.md`）记录证据。必要专项和静态检查通过；完整后端回归因 Windows access violation 未取得汇总，完整前端回归未取得最终结果，均未宣称全套通过。桌面初始化取消独立通过、后续组合批次超时，根因未证实，保留为验证稳定性限制。未修功能／硬规范问题为0，保留1条P3图结构重复读取建议。本轮没有启动第07及后续票。

提交：`2adc35a`（`feat(agents): resume approvals with latest saved configuration`），未推送。票据及本机验证日志沿用 `.scratch/` 本地追踪，不强制加入 Git。
