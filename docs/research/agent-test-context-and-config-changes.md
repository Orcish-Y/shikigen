# 智能体测试上下文与配置修改调查

> 调查日期：2026-10-31。用途：为智能体配置讨论中的 Q6 提供证据，尚非本项目规格。  
> 方法：联网阅读官方文档与第一方源码；未登录产品实测、未运行产品测试、未操作 Git。

## 1. 结论

**同一测试会话内继续发送消息，可以携带此前上下文；修改配置后的生效方式则需要单独规定。** Dify 传统 Agent、Coze Studio 有“调试入口→配置读取→历史传入执行”的源码闭环；Copilot Studio 有明确测试文档。这些证据不支持把“整个测试会话锁定首次配置，修改后必须清空”当成行业共同要求。

这是选定样本调查，不是市场占比统计。历史通常受轮数或 token 窗口限制；可见记录、实际模型上下文、持久化历史、长期记忆是不同概念。

## 2. 产品对照

| 产品与测试场景 | 同一会话历史 | 编辑后配置生效 | 重置与历史 |
|---|---|---|---|
| Dify 传统 Agent 单模型调试 | 复用 conversation，后端创建历史 Memory 并传入 prompt 组装 | 每次发送当前配置；某些修改提示重置，确认才清，取消保留当前聊天 | 显式重启清聊天树与当前会话引用；未核验刷新恢复 |
| Coze Studio 开源版编辑器调试 | 按 conversation、section、轮数读历史并交给 Agent | 每次运行读取草稿；自动保存中禁止发送。沿用同段时能组合新草稿和历史；未穷尽各编辑器主动清段条件 | 清上下文切换 section；清历史另有后端操作。未核验刷新恢复 |
| Copilot Studio：GitHub Copilot harness Preview | 明确支持多轮测试 | 当前一轮用旧配置完成，下一轮自动应用修改；新增工具、换模型和 Memory 同样处理 | New chat 无旧上下文；旧聊天存入测试历史 |
| Copilot Studio：standard harness Web app | 持续对话，Reset 才忘记此前测试 | 保存 topic 应用修改，不自动清聊天；不能外推所有配置类型 | 显式 Reset；可导出诊断 snapshot |
| Copilot Studio：standard harness Teams plan／Teams app | 支持持续对话 | 保存 topic 自动重置测试面板 | 显式 Reset 或保存 topic |

上表证据见各产品小节；面板收起后的行为、完整保留期限，均未获直接核验。

## 3. Dify：历史与当前配置可以同时存在

源码固定于官方 ZIP 的归档 commit：`8ba1adfbc414292c4b4e84a8514e0262cc3257b5`。

**直接链路**：传统 Agent 的调试 `doSend` 每次构造当前 provider、model、参数和 `model_config`；prompt 与工具配置从当前 debug context 组装。通用聊天 hook 同时加入当前 `conversation_id`。[调试发送，lines 58–146](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/web/app/components/app/configuration/debug/debug-with-single-model/index.tsx#L58-L146)、[配置组装，lines 50–119](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/web/app/components/app/configuration/debug/hooks.tsx#L50-L119)、[请求体，lines 1172–1181](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/web/app/components/base/chat/chat/hooks.ts#L1172-L1181)

后端读取同一 conversation；请求覆盖配置只允许 `InvokeFrom.DEBUGGER`，校验后成为本次有效配置。Runner 创建 `TokenBufferMemory` 并交给 prompt 组装，因此这里不是从生产 API 的会话 ID 推测测试行为。历史实现会按线程、消息和 token 限制取舍。[调试覆盖，lines 117–152](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/api/core/app/apps/agent_chat/app_generator.py#L117-L152)、[Runner，lines 72–92](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/api/core/app/apps/agent_chat/app_runner.py#L72-L92)、[历史实现](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/api/core/memory/token_buffer_memory.py)

**修改后不一律立即清空**：提示词变更、工具修改等路径派发编排事件；已有回答时显示重置提示。确认调用重启，取消只关闭提示，不回滚配置或清会话。因此保留聊天再发时，发送链仍取当时的当前配置。未逐一穷尽所有字段的提示条件。[提示词变更](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/web/app/components/app/configuration/config/index.tsx#L40-L48)、[事件订阅](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/web/app/components/app/configuration/debug/hooks.tsx#L122-L140)、[确认／取消](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/web/app/components/app/configuration/debug/index.tsx#L113-L143)、[重启清理](https://github.com/langgenius/dify/blob/8ba1adfbc414292c4b4e84a8514e0262cc3257b5/web/app/components/base/chat/chat/hooks.ts#L598-L607)

另两种模式应分开：**Chatflow** 的 LLM 节点须启用 Memory，才把此前交互加入后续 prompt，且按节点设置、不同会话不共享；这不是所有预览操作的承诺。**新 Agent beta** 的 Build mode 可以边构建边测试，但 Apply／Discard 都退出并清对话，模型与工具须退出后手改。不能统称“Dify 总是保留”。[Chatflow Memory](https://docs.dify.ai/en/cloud/use-dify/nodes/llm#memory-and-file-processing)、[新 Agent Build mode](https://docs.dify.ai/en/cloud/use-dify/build/new-agent/build#build-by-chatting)

## 4. Coze Studio：按次组合草稿与会话段历史

源码固定于官方 ZIP 的归档 commit：`fefb05ff27be1da939612fbf9faf5db62583b8ae`；开源版不自动等于扣子云全部行为。

调试 Provider 使用 `Scene.Playground`，初始化设置 `draft_mode`；调试输入在自动保存中被拦截。[Provider](https://github.com/coze-dev/coze-studio/blob/fefb05ff27be1da939612fbf9faf5db62583b8ae/frontend/packages/agent-ide/chat-area-provider/src/provider/index.tsx#L52-L62)、[草稿模式](https://github.com/coze-dev/coze-studio/blob/fefb05ff27be1da939612fbf9faf5db62583b8ae/frontend/packages/common/chat-area/chat-area/src/service/init-service/index.ts#L650-L675)、[保存中拦截](https://github.com/coze-dev/coze-studio/blob/fefb05ff27be1da939612fbf9faf5db62583b8ae/frontend/packages/agent-ide/chat-debug-area/src/index.tsx#L62-L78)

后端每次运行读取 Agent 信息，再按 conversation、section 和历史轮数加载消息。`HistoryMsg` 被传入 Agent；执行服务每次读取身份对应配置并 `BuildAgent`，草稿身份直接读草稿仓库。[按段历史](https://github.com/coze-dev/coze-studio/blob/fefb05ff27be1da939612fbf9faf5db62583b8ae/backend/domain/conversation/agentrun/internal/run.go#L115-L199)、[历史传入](https://github.com/coze-dev/coze-studio/blob/fefb05ff27be1da939612fbf9faf5db62583b8ae/backend/domain/conversation/agentrun/internal/singleagent_run.go#L43-L61)、[读取与构建](https://github.com/coze-dev/coze-studio/blob/fefb05ff27be1da939612fbf9faf5db62583b8ae/backend/domain/agent/singleagent/service/single_agent_impl.go#L93-L175)

**限定推论**：沿用同段时，下一次调试可以使用此时草稿＋该段历史；运行层没有锁住首次测试配置的要求。未穷尽全部编辑器是否主动清段，不能写成“所有修改都无提示保留历史”。

清上下文 hook 先停止响应，再清上下文并更新 section；历史查询按段限定。另有 `ClearHistory` 删除旧 conversation 并新建，二者不能混称。[清上下文](https://github.com/coze-dev/coze-studio/blob/fefb05ff27be1da939612fbf9faf5db62583b8ae/frontend/packages/common/chat-area/chat-area/src/hooks/messages/use-clear-context.ts#L85-L115)、[两种后端操作](https://github.com/coze-dev/coze-studio/blob/fefb05ff27be1da939612fbf9faf5db62583b8ae/backend/application/conversation/conversation.go#L59-L124)

## 5. Copilot Studio：配置更新有直接文字说明

GitHub Copilot harness 文档明确当前一轮保持旧配置、下一轮自动更新，涵盖模型和工具；New chat 清上下文并保存旧会话到历史。页面最后更新 2026-10-21，虽显示授权提示，上述正文可读。[Edit your agent while testing / Start a new conversation](https://learn.microsoft.com/en-us/microsoft-copilot-studio/agents-experience/authoring-test-bot)

Standard harness 测试页的宿主分页必须分开：Web app 保存 topic 不清聊天；Teams 两种分页保存 topic 自动重置。这里只证明 topic 保存，不推定所有模型／工具修改。[Use the test chat](https://learn.microsoft.com/en-us/microsoft-copilot-studio/authoring-test-bot#use-the-test-chat)

## 6. 既定四样本的适用边界

以下由主 agent 联网复核，均不计作专门预览产品的证据：

- **DeepSeek Harness**：存活 Agent 保持 preset revision，重启恢复采用当前定义；这是运行时生命周期。[Preset registry](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/preset/agent-preset-registry/README.md)
- **Hermes**：默认系统 prompt 固定，`refresh-prompts` 下一轮更新并保留 history、session ID、tool list；这是普通会话显式刷新。[Sessions](https://hermes-agent.nousresearch.com/docs/user-guide/sessions#refresh-prompts-after-a-profile-update)
- **OpenClaw**：普通 Session 连续／手动重置；相关页面的 reset 身份描述有差异，本次不引申精确 ID 行为。[Session](https://docs.openclaw.ai/concepts/session)
- **deer-flow**：可核验 Custom Agent 与 thread 绑定；未取得专门测试抽屉证据，本机参考目录不可用。[API](https://github.com/bytedance/deer-flow/blob/main/backend/docs/API.md)

## 7. 调查后的设计建议与后续决策

建议把 Q6 拆开：同一测试会话携带历史；下一次发送使用当前草稿，运行中的一轮保持开始时配置；另提供显式“清空并重新测试”。前者方便连续迭代，后者方便验证空白上下文效果，避免旧回答／工具结果干扰对新配置的判断。

上述建议在调查后已获用户确认，用户又将历史保留限定为当前编辑期间的内存状态；本项目已完成的配置与测试规则统一见[配置决议](../wayfinder/agent-management/tickets/003-agent-configuration.resolution.md)。本报告只保存外部研究事实与当时的设计启发，不独立维护产品规格。源码阅读没有验证外部产品的折叠、导航、刷新、崩溃恢复及全部编辑路径，不把未知算作已支持。
