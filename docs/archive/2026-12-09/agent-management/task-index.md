# 智能体管理与会话接入：开发票索引

> 历史记录。保留原状态与阶段说明；首版 12 张开发票已完成，当前行为见[开发指南](../../../wayfinder/agent-management/README.md)。

2026-11-03 用户确认以下 12 张纵向开发票的粒度与阻塞关系后发布。规格为[智能体管理与会话接入首版规格](PRD.md)，原规格与已结案 Wayfinder 保持不变；本轮只发布票据，未开始产品实现。

每张票独立保存交付行为与验收标准，状态均为 ready-for-agent。只有其 Blocked by 中所有票据均完成后才可开始；ready-for-agent 表示信息完整，不表示没有阻塞。

> **开工前阅读：** 先读对应开发票与规格；实施第07–11票前，还须阅读[智能体委派扩展指南](../../../wayfinder/agent-management/delegation-extension-guide.md)第3、4、6节及本票 Comments，核对扩展接口和兼容要求。本期子类型支持独立工具配置，旧交集约束已被最新确认覆盖；[已保存智能体与多层委派](../../../wayfinder/agent-management/delegation-extension-guide.md#5-下一轮开始前需要确认的产品规则)属于下一轮，不能提前实现。本轮需要落实的内容按指南第4节逐票对应。

| 开发票 | 直接阻塞票 |
| --- | --- |
| [01：内置智能体与历史会话接入](../../../wayfinder/agent-management/implementation/01-builtin-agent-history.md) | 无 |
| [02：基础配置编辑与运行生效](../../../wayfinder/agent-management/implementation/02-edit-agent-configuration.md) | [内置智能体与历史会话接入](../../../wayfinder/agent-management/implementation/01-builtin-agent-history.md) |
| [03：创建、复制与选择智能体开聊](../../../wayfinder/agent-management/implementation/03-create-copy-and-select-agent.md) | [基础配置编辑与运行生效](../../../wayfinder/agent-management/implementation/02-edit-agent-configuration.md) |
| [04：默认智能体与启停管理](../../../wayfinder/agent-management/implementation/04-default-agent-and-availability.md) | [创建、复制与选择智能体开聊](../../../wayfinder/agent-management/implementation/03-create-copy-and-select-agent.md) |
| [05：工具选择与稳定引用](../../../wayfinder/agent-management/implementation/05-tool-selection-and-stable-references.md) | [创建、复制与选择智能体开聊](../../../wayfinder/agent-management/implementation/03-create-copy-and-select-agent.md) |
| [06：最新配置下的审批恢复](../../../wayfinder/agent-management/implementation/06-resume-with-latest-configuration.md) | [工具选择与稳定引用](../../../wayfinder/agent-management/implementation/05-tool-selection-and-stable-references.md) |
| [07：固定子智能体能力约束](../../../wayfinder/agent-management/implementation/07-fixed-subagent-capabilities.md) | [最新配置下的审批恢复](../../../wayfinder/agent-management/implementation/06-resume-with-latest-configuration.md) |
| [08：删除智能体与历史保留](../../../wayfinder/agent-management/implementation/08-delete-agent-and-retain-history.md) | [默认智能体与启停管理](../../../wayfinder/agent-management/implementation/04-default-agent-and-availability.md)、[最新配置下的审批恢复](../../../wayfinder/agent-management/implementation/06-resume-with-latest-configuration.md) |
| [09：草稿的临时多轮测试](../../../wayfinder/agent-management/implementation/09-draft-multiturn-test.md) | [创建、复制与选择智能体开聊](../../../wayfinder/agent-management/implementation/03-create-copy-and-select-agent.md) |
| [10：测试中的工具、审批与停止](../../../wayfinder/agent-management/implementation/10-test-tools-approvals-and-stop.md) | [固定子智能体能力约束](../../../wayfinder/agent-management/implementation/07-fixed-subagent-capabilities.md)、[草稿的临时多轮测试](../../../wayfinder/agent-management/implementation/09-draft-multiturn-test.md) |
| [11：编辑离开与测试资源清理](../../../wayfinder/agent-management/implementation/11-editor-exit-and-test-cleanup.md) | [测试中的工具、审批与停止](../../../wayfinder/agent-management/implementation/10-test-tools-approvals-and-stop.md) |
| [12：跨尺寸完整操作闭环](../../../wayfinder/agent-management/implementation/12-responsive-end-to-end-workflows.md) | [删除智能体与历史保留](../../../wayfinder/agent-management/implementation/08-delete-agent-and-retain-history.md)、[编辑离开与测试资源清理](../../../wayfinder/agent-management/implementation/11-editor-exit-and-test-cleanup.md) |

发布时可立即开始的是[内置智能体与历史会话接入](../../../wayfinder/agent-management/implementation/01-builtin-agent-history.md)。[创建、复制与选择智能体开聊](../../../wayfinder/agent-management/implementation/03-create-copy-and-select-agent.md)完成后，默认／启停、工具引用和基础草稿测试三条路径可以分别推进；后续持续按真实完成状态选择 frontier，不将文件排序误当成全线串行依赖。

[第 09 票](../../../wayfinder/agent-management/implementation/09-draft-multiturn-test.md)和[第 10 票](../../../wayfinder/agent-management/implementation/10-test-tools-approvals-and-stop.md)已完成。草稿测试的会话隔离见[第 09 票实现记录](../../../wayfinder/agent-management/draft-test-implementation.md)，工具、审批与停止见[第 10 票实现说明](../../../wayfinder/agent-management/draft-test-tools-development.md)。[第 11 票](../../../wayfinder/agent-management/implementation/11-editor-exit-and-test-cleanup.md)的依赖已满足。隐藏到托盘时保留测试，确认离开时清理，重新进入智能体页面时检查并补清遗留测试。[第 11 票系统分析](../../../wayfinder/agent-management/editor-exit-development.md)

## 共同验收约定

- 第07–11票的实施方案及最终验证交接需说明[委派扩展指南](../../../wayfinder/agent-management/delegation-extension-guide.md)中适用于本票的接口约束如何落实，并将实际方案、验证入口及剩余兼容限制记录在本票 Comments 或实现记录中；不能只保留链接而不核对，也不能把下一轮建议算作本轮已实现。
- 每票交付可演示的用户行为，包含其需要的持久化、API、执行与界面接入，以及相应测试；不把该票的专项验证统一推迟到最后。局部准备性重构应先保持既有行为与回归，再接入新能力。
- 使用规格中用户已确认的测试边界：主要通过公开 HTTP API／SSE 验证真实 Runtime、存储、checkpoint 和可观察工具副作用，只替换模型与外部服务；页面使用现有 React 用户操作层 DOM 测试，真实尺寸与宿主行为补充浏览器／WebView 验收。
- 只断言外部行为、公开事实和副作用，不将私有方法调用、内部类字段或具体表结构当作验收目标。错误路径、边界、结果待确认、并发与重复提交应随相关能力进入同票覆盖。
- 设计依据使用规格中链接的三份就绪调整稿及最新 UI 调整记录；功能、配置生效、测试资源所有权仍按规格执行。新增或修改前端样式使用 StyleX，复用主题与基础控件。
- 实现中的最终项目验证交给显式指定 gpt-6-luna、max 推理强度的轻量测试子 agent；若不可用，说明替代模型或验证限制。主 agent 交接完整规格、票据、验收标准、实现方案、改动范围、风险、已有结果、准确命令及环境权限，并负责修复。
- 验证命令、测试先例和整体要求沿用[规格的 Testing Decisions](PRD.md#testing-decisions)。按改动执行专项检查和必要回归，只有新变化、失败或覆盖缺口需要时才追加已经通过的检查。
- 慢测试和原生验收前检查权限、端口、二进制与源码、依赖及正常加载耗时；独立验证可以并行，共享数据库、端口、构建目录或原生窗口需隔离或串行。首次失败保留断言、堆栈和现场，重复通过也不能抹去原失败。
- 验证报告包含实际模型、范围、命令、通过／失败／跳过数量、失败复现、日志或截图位置和剩余覆盖缺口；环境阻塞和未执行单独列出，不能算通过。主 agent 核对证据后才更新完成状态，不通过删除测试或放宽断言取得通过。
- 本次发布不授权修改 Git、staged、commit、协作规则或启动产品实施；后续实现按用户另行指令推进。票据讨论和验证结论追加到各票的 Comments，原规格与 Wayfinder 不因发布子票而修改。


## 后续委派扩展的交接

2026-11-16：用户希望下一轮支持将已保存智能体作为委派对象，本轮先梳理扩展位置及兼容要求。统一指导见[智能体委派扩展指南](../../../wayfinder/agent-management/delegation-extension-guide.md)，包括当前代码核对、装配结果与执行归属、精确审批恢复、消息身份、删除协调、测试资源所有权及升级验收。

第07–11票的相关提醒追加在各票 Comments；本期完成固定 general／bash、删除和临时测试，不新增本轮开发票、不改阻塞关系或完成状态。最新确认已覆盖旧交集规则：子显式模型优先、否则继承主实际模型；显式子工具独立、未配置继承、空列表无工具。下一轮[已保存智能体委派与有界多层委派](../../../wayfinder/agent-management/delegation-extension-guide.md#5-下一轮开始前需要确认的产品规则)共同规划，具体深度、目标许可等仍待确认；不将指南中的设计当作已交付接口。第07票发布实现前尤其需要记录子暂停归属、图重建及整树收尾的扩展方式，以免后续只能将缺失事实的旧审批判为不兼容。

## 实施进度

2026-11-04：[01：内置智能体与历史会话接入](../../../wayfinder/agent-management/implementation/01-builtin-agent-history.md)已完成，状态为 done；验证报告（本机 `.scratch/agent-management/verification/report.md`）保留完整运行与定向复验结果及剩余覆盖限制。下一张满足阻塞条件的是[02：基础配置编辑与运行生效](../../../wayfinder/agent-management/implementation/02-edit-agent-configuration.md)，本次没有启动第 02 张票。


2026-11-05：本次只推进第02票。此前误按02–12整批实施的未提交源码与记录，完整隔离在 `../overscope-20261105/`；03–12保持未交付状态，原Wayfinder决议不变。

2026-11-05：[02：基础配置编辑与运行生效](../../../wayfinder/agent-management/implementation/02-edit-agent-configuration.md)已完成，状态为done；本票最终验证（本机 `.scratch/agent-management/verification/02-final/report.md`）与审查记录（本机 `.scratch/agent-management/verification/02-final/review.md`）已核对。下一张满足依赖的是第03票，本次没有启动；03–12不纳入本次交付。

2026-11-05：[03：创建、复制与选择智能体开聊](../../../wayfinder/agent-management/implementation/03-create-copy-and-select-agent.md)已完成，状态为done；最终验证（本机 `.scratch/agent-management/verification/03-final/report.md`）119项通过，静态检查与构建通过，两轴审查修复后无遗留发现。本次只交付03；当前满足阻塞条件的 frontier 为[04：默认智能体与启停管理](../../../wayfinder/agent-management/implementation/04-default-agent-and-availability.md)、[05：工具选择与稳定引用](../../../wayfinder/agent-management/implementation/05-tool-selection-and-stable-references.md)、[09：草稿的临时多轮测试](../../../wayfinder/agent-management/implementation/09-draft-multiturn-test.md)，均未启动。


2026-11-06：[04：默认智能体与启停管理](../../../wayfinder/agent-management/implementation/04-default-agent-and-availability.md)已完成，状态为 done；最终验证（本机 `.scratch/agent-management/verification/04-final/report.md`）去重123项通过，静态检查及构建通过，双轴审查（本机 `.scratch/agent-management/verification/04-final/review.md`）无未修功能/硬规范问题（保留2条P3建议）。用户修订为当前默认项禁止停用或删除，须先切换默认；第08票同步约束，本轮未实施删除。当前可推进的 frontier 为第05票与第09票，均未启动；本轮没有启动后续票。

2026-11-06：[05：工具选择与稳定引用](../../../wayfinder/agent-management/implementation/05-tool-selection-and-stable-references.md)已完成，状态为done；最终验证（本机 `.scratch/agent-management/verification/05-final/report.md`）去重207项通过，静态检查与构建通过，两轴审查（本机 `.scratch/agent-management/verification/05-final/review.md`）修复后无遗留发现。已交付工具选择、稳定ID装配、失效保留及审批身份记录；完整最新配置审批恢复由06接续。当前可推进的frontier为[06：最新配置下的审批恢复](../../../wayfinder/agent-management/implementation/06-resume-with-latest-configuration.md)与[09：草稿的临时多轮测试](../../../wayfinder/agent-management/implementation/09-draft-multiturn-test.md)，均未启动。

2026-11-09：[06：最新配置下的审批恢复](../../../wayfinder/agent-management/implementation/06-resume-with-latest-configuration.md)已完成，状态为done；已交付最新配置的兼容校验与精确恢复、不兼容审批失效、临时故障重试、停用禁止继续但可取消、历史读取及旧动作不重放。最终验证（本机 `.scratch/agent-management/verification/06-final/report.md`）保留必要专项、静态检查及完整回归未核实／桌面组合超时限制；两轴审查（本机 `.scratch/agent-management/verification/06-final/review.md`）无未修功能或硬规范问题，保留1条P3建议。当前可推进的frontier为[07：固定子智能体能力约束](../../../wayfinder/agent-management/implementation/07-fixed-subagent-capabilities.md)、[08：删除智能体与历史保留](../../../wayfinder/agent-management/implementation/08-delete-agent-and-retain-history.md)、[09：草稿的临时多轮测试](../../../wayfinder/agent-management/implementation/09-draft-multiturn-test.md)，均未启动。

2026-11-12：第06票按用户要求修订为取消时立即完成工具与checkpoint收尾；SQLite统一使用聊天数据库，业务终结与checkpoint同事务提交／回滚，删除下一次新Run的延迟清理。本轮验证（本机 `.scratch/agent-management/verification/terminal-20261112.md`）去重129项，128通过、1环境跳过；未暂存、未提交，未推进后续票。

2026-11-13：按用户确定的最小结构，将database与checkpointer配置合为storage.path/type，当前type仅支持sqlite；同步真实配置、示例与消费者。数据库格式和取消事务不变，配置专项结果见验证记录（本机 `.scratch/agent-management/verification/storage-config-20261113.md`）。本轮未操作暂存区或提交，未推进后续票。

2026-11-13：按用户要求将运行取消意图统一为abort_event，关闭应用时也取消本地执行并持久化收尾；专项验证（本机 `.scratch/agent-management/verification/single-abort-shutdown-20261113.md`）覆盖51个唯一测试ID，最终均通过，静态检查通过。首次测试锁误用和夹具参数缺失已修正并保留证据；未操作暂存区或提交，未推进后续票。


2026-11-16：[07：固定子智能体能力约束](../../../wayfinder/agent-management/implementation/07-fixed-subagent-capabilities.md)已完成，状态为done；委派开关、子模型覆盖／继承、独立工具、按执行者审批精确恢复、进程重启与取消收尾已接通。实际接口及扩展交接见[实现记录](../../../wayfinder/agent-management/fixed-subagent-implementation.md)，结果与覆盖限制见最终验证（本机 `.scratch/agent-management/verification/07-final/report.md`）及两轴审查（本机 `.scratch/agent-management/verification/07-final/review.md`）。全库尝试中止、基准旧测试／损坏恢复故障与SDK expectedFailure不算通过。当前frontier为08与09，均未启动；10仍等待09，本轮未推进后续票。

2026-12-04：[08：删除智能体与历史保留](../../../wayfinder/agent-management/implementation/08-delete-agent-and-retain-history.md)已完成。软删除保留原会话归属，待审批先取消，正在运行时阻止删除。新建会话只返回 ID，选中后独立查详情。验证报告（本机 `.scratch/agent-management/verification/08-final/report.md`）记录专项、构建与全量限制。下一张满足条件的是第 09 票。

2026-12-08：[09：草稿的临时多轮测试](../../../wayfinder/agent-management/implementation/09-draft-multiturn-test.md)已完成。测试隔离于正式会话，保存后保持当前编辑器与测试，正常离开后释放资源。最终验证（本机 `.scratch/agent-management/verification/09-final/report.md`）保留原生桌面截图、API／SSE 与 DOM 结果、旧回归超时的基线对照及覆盖范围。下一张满足条件的是第 10 票。

2026-12-09：[10：测试中的工具、审批与停止](../../../wayfinder/agent-management/implementation/10-test-tools-approvals-and-stop.md)已完成。草稿工具和固定子任务可在抽屉中审批、继续及停止，清空后下一次发送创建新测试。验证报告（本机 `.scratch/agent-management/verification/10-final/report.md`）记录 HTTP／SSE、DOM、桌面和完整回归的结果及限制。

2026-12-09：[11：编辑离开与测试资源清理](../../../wayfinder/agent-management/implementation/11-editor-exit-and-test-cleanup.md)已接入。确认离开时等待测试收尾，重新进入时发一次请求，由后端检查并清理遗留测试。最小化恢复和无托盘退出的桌面用例已通过，实际托盘恢复待在能注册托盘图标的 Windows 会话复验。验证记录（本机 `.scratch/agent-management/verification/11-final/report.md`）

[第 12 票系统分析](../../../wayfinder/agent-management/responsive-workflow-development.md)整理了四种窗口尺寸下的用户操作、布局调整和验收顺序。

2026-12-09 [第 11 票](../../../wayfinder/agent-management/implementation/11-editor-exit-and-test-cleanup.md)完成真实托盘复验。[第 12 票](../../../wayfinder/agent-management/implementation/12-responsive-end-to-end-workflows.md)完成四种尺寸的 WebView 操作验收，状态均为 done。第 11 票托盘日志（本机 `.scratch/agent-management/verification/11-final/native-tray-desktop-rebuilt.log`） · 第 12 票验收结果（本机 `.scratch/agent-management/verification/12-final/report.md`）
