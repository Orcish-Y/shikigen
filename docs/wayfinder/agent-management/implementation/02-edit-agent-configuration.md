# 02: 基础配置编辑与运行生效

> 本票已完成。正文、验收项与 Comments 保留当时的记录；最终行为以[实施索引](index.md)和[开发指南](../README.md)为入口。

**What to build:** 用户能编辑内置智能体的名称、图标、说明、系统指令与模型名称，保存后在下一次执行入口（新运行或审批继续）观察到新配置生效；失败和结果待核实时仍保留可继续编辑的草稿。

**Blocked by:** [01：内置智能体与历史会话接入](01-builtin-agent-history.md)。

**Status:** done

**规格：** [智能体管理与会话接入首版规格](../../../archive/2026-12-09/agent-management/PRD.md)。

**关联用户故事：** 7、11、12、13、14、20、21、22、42、43、66、67。

- [x] 从预览进入编辑后隐藏智能体列表；顶部资料使用名称与说明竖排、图标顶部对齐及自适应高度，下方为系统指令／配置双栏；返回时保留刚编辑智能体的选中与预览。
- [x] 名称必填，预设图标或 emoji 与说明选填；系统指令以 Markdown 原文编辑，保存后预览按文档内容展示并可复制原文。
- [x] 初始预填可以清空；未设置、空字符串或全空白指令均不向模型添加该主智能体的系统消息，不补默认句子或空占位系统消息，移除工厂的隐藏默认回退。
- [x] 支持继承全局模型或覆盖模型名称，并显示最终供应商及模型；显式模型名称拒绝全空白，不新增供应商、服务地址或凭据编辑。
- [x] 保存只做字段与配置校验，不真实调用模型或业务工具；保存成功后重新读取预览能获得一致的已保存配置。
- [x] 保存修改 `config.json.agent_library`，不向 SQLite 双写智能体配置；与工具库共用配置提交协调和冲突检查，保留其他分组、软删除标志与原环境变量引用。
- [x] 常驻运行服务通过智能体身份读取配置并装配执行；日常新运行和审批继续均使用入口读取的最新已保存内容，未保存草稿不影响日常会话，执行期间保存不重装当前阶段。审批继续保留同一Run、精确checkpoint及原待审批工具调用，不缓存旧Graph用于恢复。
- [x] 保存不重建运行服务、执行注册表、应用生命周期或持久存储，也不原地替换全局共享 Agent；既有审批、取消及运行观察保持可用，工具变更恢复的完整规则由后续审批票补足。
- [x] 通过可控模型从公开 API 观察实际系统消息和模型选择，证明有指令、无指令与模型覆盖确实生效；同时覆盖保存与发送并发时入口取得一致配置。
- [x] 明确保存失败保留草稿并显示原因；保存响应丢失等结果不明场景先读取核实，不清空草稿、盲目重复创建或假装保存成功。
- [x] 未保存返回提供保存并离开／放弃并离开／继续编辑；保存失败或结果未核实留在编辑器，放弃后恢复已保存事实；配置草稿不自动落盘或跨重启恢复。
- [x] DOM 操作覆盖编辑、校验、返回选择、脏草稿保护与保存反馈；运行及工厂相关回归通过，共用组件新增或修改样式遵守 StyleX 约定。

验收遵循[共同验收约定](../../../archive/2026-12-09/agent-management/task-index.md)；本票完成时即可演示“修改指令或模型，保存，再通过既有会话验证下一轮采用新配置”。

## Comments

2026-11-05：本次实施仅限第02票。误扩到03–12的未提交改动已完整保存到 `../overscope-20261105/`，未混入本票交付。

- 新增版本化配置读取／保存 API；只允许编辑名称、图标、说明、系统指令和模型名称。保存原子替换 `config.json.agent_library`，与工具库共享锁及冲突检查，保留其他配置分组和字面环境引用。
- 每个新运行按稳定智能体ID读取已保存快照并装配Graph，继续使用同一Runtime、注册表和checkpointer；当前阶段及其审批保留接收时的Graph。空白指令不补主系统消息。
- 编辑器使用StyleX，支持Markdown、模型继承／覆盖、脏草稿三选离开及保存结果核实。核实会同步已保存基线并保留当前草稿。
- 风险按配置并发写入和Runtime执行边界判断，选择公开API／SSE、运行／审批／消息回归、编辑器DOM和受影响文件静态检查及前端构建；不默认扩展全库或原生宿主排障。最终轻量验证报告见 `../verification/02-final/report.md`，主agent已核对实际验证结果。

2026-11-05 验证结案：gpt-6-luna / max 执行最终验证。配置编辑API的6个唯一用例、消息契约8个唯一用例、Runtime 20项、消息序列4项和编辑器DOM 8项均已通过；Ruff、限定10个产品文件的ty、TypeScript及生产构建通过。首次失败及夹具修复后的定向复测、Windows旧批次崩溃与未执行范围见最终报告（本机 `.scratch/agent-management/verification/02-final/report.md`）；双轴审查和修复记录见审查报告（本机 `.scratch/agent-management/verification/02-final/review.md`）。未把旧批次崩溃记为整批通过，未进行全库、真实模型或原生宿主验收。第12票的完整跨尺寸闭环仍待后续实施，本次不启动第03票。

提交：`b73cafb` — `feat(agents): edit configuration and apply it to new runs`。提交仅含第02票，工作树已核对干净。

2026-11-05 后续调整：删除独立的GET /api/agents/{agent_id}/configuration，将原始configuration、version与global_model_name并入现有GET /api/agents/{agent_id}；原data预览封装保持兼容，编辑与保存核实统一调用getAgent。按中风险执行接口专项，8个API用例、1个前端请求适配用例及Ruff／ty／TypeScript检查通过；本轮无样式或交互逻辑变化，不重复生产构建或整份DOM套件。详见接口合并验证（本机 `.scratch/agent-management/verification/detail-endpoint/report.md`）。

2026-11-05 后续简化：按用户要求，RunRecoveryCoordinator仅接收一个agent，直接调用其checkpoint读取能力；删除resolve_run_agent参数、字段、选择分支和RunService对应传参。只修改recovery.py与runs.py的相关接线。gpt-6-luna / max执行13项恢复／审批专项，全部通过（20.197秒），Ruff、格式和两文件ty检查通过；未扩大前端、构建或进程崩溃矩阵。见单Agent恢复验证（本机 `.scratch/agent-management/verification/single-recovery-agent/report.md`）。

2026-11-05 后续边界调整：将RunService的_phase_agents、Graph创建／清理和审批时的选择移入装配层注入的RuntimeAgent。RunService启动和恢复都只使用self.agent，保留归属可用性的业务检查；固定Graph仍可直接注入。RuntimeAgent实现astream_events／aget_state并内部保留每个会话的运行绑定，保证新运行读取最新配置、暂停运行继续原配置。跨会话交错审批和取消后重跑已通过公开API验证。gpt-6-luna / max执行37个唯一相关用例全部通过，Ruff／ty通过；新增测试首次漏传分页limit的错误及定向修复记录见Runtime Agent边界验证（本机 `.scratch/agent-management/verification/runtime-agent-boundary/report.md`）。

2026-11-05 后续装配调整：open_runtime仅打开资源，将服务与执行入口统一交给assemble_runtime装配；启动时不再预建默认Graph，也不保留默认Graph回退。Runtime持有AgentService（agents）；RuntimeAgent在实际执行或读取checkpoint时根据会话归属ID调用create_run_agent。新运行读取最新保存的配置，进程内审批沿用原运行Graph；重启恢复按会话归属重建Graph。显式注入固定Agent与提供Graph工厂互斥。第02票的新会话仍归属内置智能体，不提前实现后续选择／默认智能体建会话能力。gpt-6-luna / max完成34个唯一专项用例，最终全部通过；Ruff、格式与三个运行时文件的ty检查通过。新增恢复测试的归属前提及桌面生命周期夹具缺少显式配置已修正，保留首次失败证据；见按需装配验证（本机 `.scratch/agent-management/verification/lazy-agent-assembly/report.md`）。

2026-11-05 装配入口收敛：按用户要求删除assemble_runtime的agent、graph_factory、executions和ingestor入参及对应可选分支；统一在内部创建RuntimeAgent、ExecutionRegistry和RunEventIngestor，保证共享同一注册表。Runtime.agent类型同步明确为RuntimeAgent。所有调用方已调整，固定Agent的单元测试仅在tests/runtime_fixtures.py局部替换装配层依赖；消息取消／失败测试使用Runtime内部的事件接入器，原断言保持不变。gpt-6-luna / max执行31个预选专项用例（消息故障10、执行恢复11、调用方10），全部通过、无失败或跳过；26文件Ruff与格式检查、composition.py的ty检查通过。未扩大前端构建、原生桌面或全库回归；见装配入参简化验证（本机 `.scratch/agent-management/verification/assembly-inputs/report.md`）。

2026-11-05 重复字段清理：删除Runtime.agent字段和装配赋值，execution_agent只作为局部依赖传给RunService；两处测试改为通过runtime.runs.agent访问同一对象，保留原断言。按引用可查全的低风险调整处理，由主agent完成三文件Ruff／格式、composition.py类型检查及两个直接受影响用例，2项全部通过（6.980秒）、无失败或跳过；未扩大回归。测试日志见定向验证（本机 `.scratch/agent-management/verification/readonly-store/runtime-agent-field.stderr.log`）。

2026-11-05 智能体服务统一运行绑定：删除RuntimeAgent与装配层execution_agent，RunService不再接收或持有常驻agent；新运行、审批继续及checkpoint恢复均向AgentService.get_run_agent取得实际Graph，再交给执行协调器。服务按(thread_id, run_id)保留Graph，下一run读取最新配置，同run审批复用原实例，冷恢复按会话归属重建；新运行装配时清理终态绑定。已提交run的装配失败由协调器fail_start沿用既有结算、回滚重试及关闭流程，避免悬空running；新增两个专项用例验证失败结算重试不重建模型及shutdown回收。测试仅在智能体服务边界替换可控Agent，保留原业务断言。按执行生命周期与恢复边界的高风险调整选择模块专项：gpt-6-luna / max执行配置／真实运行17项、生命周期／恢复20项、消息故障及调用方14项，共51项全部通过，无失败或跳过；14文件Ruff／格式和5个产品文件ty通过。未扩大前端构建、原生桌面或进程crash矩阵；见服务统一运行绑定验证（本机 `.scratch/agent-management/verification/service-run-agents/report.md`）。

2026-11-05 恢复时使用最新配置：按用户要求及既有PRD规则，移除get_run_agent(thread_id, run_id)、按run缓存Graph和AgentService对ChatStore的依赖；运行与恢复入口先查询会话agent_id，再调用create_run_agent(agent_id)读取最新配置并装配。本条取代前文按run保留旧Graph用于审批恢复的实施策略。正在执行的阶段继续使用入口取得的Graph；保存后的新运行和审批继续读取最新指令／模型，保留同一Run、精确checkpoint、原工具调用ID及参数，不重新生成待审批动作。公开HTTP／SSE已验证P1暂停、保存P2、同run恢复采用P2及新模型、原工具只执行一次；非内置智能体跨重启恢复也采用新保存的P2。gpt-6-luna / max执行33个唯一专项用例全部通过，无失败或跳过；16文件Ruff／格式和4个产品文件ty通过。完整工具变更兼容规则仍属于后续审批票，未扩大本票；见最新配置恢复验证（本机 `.scratch/agent-management/verification/latest-agent-configuration/report.md`）。

2026-11-05 配置模块重构：AgentStore收敛为read_snapshot与update_configuration，统一返回AgentLibrarySnapshot（配置与对应版本），集中负责快照隔离、版本冲突、原子更新和取消期间提交完成；移除Store层单个智能体CRUD。AgentService统一查找及软删除规则，负责列表／详情预览、编辑和按ID装配，删除多余的公开get_configuration与配置查询中的SQLite上下文依赖；get_history_configurations明确当前历史归属读取入口，调用方同步。保存改为直接消费更新后的快照，去掉nonlocal回传、重复文件读取和解析；原子写入返回实际提交字节用于版本计算，内存读写隔离可变列表。HTTP结构、配置格式、其他分组与环境引用、生效规则保持原有契约。新增6个Store契约用例，gpt-6-luna / max完成存储6项、配置编辑8项、管理及直接依赖16项，共30项全部通过，0失败、0跳过；7文件Ruff／格式及5产品文件ty通过。首轮清单命令的PowerShell标量展开错误发生在用例加载前，修正后保留原日志并完成全部目标验证；见模块重构验证（本机 `.scratch/agent-management/verification/agent-module-refactor/report.md`）。
