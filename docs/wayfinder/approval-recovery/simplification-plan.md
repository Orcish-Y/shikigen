# 审批恢复简化方案

**2026-12-21 修订 · 基于 `7b465ca`**

## 一、恢复时使用当前智能体的审批策略

用户提交决定后，系统从原 checkpoint 继续运行。LangChain 按最新策略判断哪些调用还需要审批。后端只允许把决定交给原来那次工具调用。

**如果工具仍可用，但已取消审批要求，用户对旧请求提交的拒绝不会阻止该工具执行。** 运行详情仍保留用户提交的拒绝记录。重启应用本身不会触发工具执行。

## 二、为什么要核对工具调用 ID

[审批中间件](../../../packages/harness/shikigen/core/approval.py#L67)处理的是同一个中断里按顺序排列的决定。例如，暂停时只有 A 需要审批，恢复时只有 B 需要审批。虽然两次都只有一个动作，给 A 的批准也不能用于 B。

以下为前期本地实验，使用 LangChain 1.5.3、LangGraph 1.3.0、模型替身和内存 checkpoint。前两项直接使用官方中间件，第三项使用项目审批中间件并绕过恢复前业务校验。实验没有调用真实写文件或命令行工具。

| 场景 | 已观察到的行为 | 对方案的影响 |
| --- | --- | --- |
| 单项审批，删除工具后批准，审批中间件仍在 | 工具节点返回 `status="error"` 的 `ToolMessage`，模型继续 | 不必仅因工具不在当前列表中就提前结束 Run |
| 删除工具时也移除相应审批规则，提交拒绝 | 模型收到工具不存在的错误，未收到拒绝反馈，工具没有执行 | 被删除的工具无法产生副作用，但拒绝反馈可能改变 |
| 同一中断审批 `write_file` 与 `bash`，删除前者，提交两个决定 | 抛出 `ValueError: Number of human decisions (2) does not match number of hanging tool calls (1).`，两个工具均未执行 | 混合审批需要明确的失败行为，不能自行删掉某个决定并按新位置重排 |

## 三、恢复流程

1. [恢复入口](../../../packages/harness/shikigen/runtime/recovery.py#L161)核对会话、Run、最新待审批事件和请求携带的 checkpoint ID，读取当前智能体并装配执行图。
2. [暂停信息收集器](../../../packages/harness/shikigen/core/graph_pause.py)读取指定快照，核对待执行节点、中断、原工具调用和子图审批来源。启动检查到此为止，不接收决定，也不调用工具。
3. [审批事务](../../../packages/harness/shikigen/runtime/run_transitions.py#L459)复核 Run 状态和待审批记录。[请求校验](../../../packages/harness/shikigen/core/approval.py#L113)检查中断 ID、决定数量和原审批允许的决定类型。后端按原动作顺序取出 `tool_call_id`，只将它补到传给 LangGraph 的决定副本中。前端请求和 `approval_resolved` 事件保持原格式。
4. 事务保存用户决定并将 Run 切换为 `running`。提交成功后，Runtime 用 `Command(resume=...)` 恢复执行。
5. LangChain 重新筛选需要审批的调用，并检查决定数量。项目的 `ToolIdentityApprovalMiddleware._process_decision()` 核对调用 ID，匹配后交给官方实现处理批准、拒绝及当前允许的决定类型。

同一会话仍使用原有锁。新审批保留工具来源 `tool_reference`，不再记录输入 Schema，也不再计算或写入图签名。旧记录中的签名仍可读取，不参与恢复判断。

## 四、配置变化与执行结果

| 场景 | 结果 |
| --- | --- |
| 请求过期、决定缺失或不符合原审批要求 | 拒绝本次提交，保留待审批状态 |
| 同名工具更换实现或调整参数结构 | 把原参数交给当前工具，参数错误由框架处理 |
| 取消选用工具，当前已无待审批动作 | 工具节点返回工具缺失错误，模型可以继续 |
| 工具仍可用，当前已无待审批动作 | 按最新策略直接执行，旧决定不再参与执行 |
| 当前仍有待审批动作，但数量发生变化 | 官方中间件报告数量不匹配，不裁剪或重排决定 |
| 数量相同但动作错位 | 项目中间件拒绝错配的决定 |
| 当前策略不再允许已提交的决定类型 | 官方中间件报告决定类型错误 |
| 配置仍引用已被删除的工具库条目 | [工具装配](../../../packages/harness/shikigen/core/agent_assembly.py)可能提前失败，尚未进入工具节点 |

审批决定一旦落库，后续的数量、调用 ID 或决定类型不匹配都按执行失败收尾。HTTP 请求已被接收，客户端从 SSE 或 Run 详情读取 `execution_failed`。此时不会自动重试工具，也不会把审批恢复成待处理状态。

## 五、验证入口

- [审批暂停](../../../tests/test_approval_pause.py)与[恢复](../../../tests/test_approval_resume.py)覆盖准确快照、缺失节点、重复提交、事务回滚和内部调用 ID。
- [审批配置变化](../../../tests/test_agent_approval_configuration_api.py)覆盖工具替换、移除、规则取消、审批对象变化和旧图签名。
- [固定子 Agent](../../../tests/test_fixed_subagents_api.py)覆盖重启恢复、子图策略变化，以及并行委派使用相同内部调用 ID 时分别批准和拒绝。
