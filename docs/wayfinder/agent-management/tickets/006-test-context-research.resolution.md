# 调查智能体测试上下文与配置修改的生效规则：调查结论

日期：2026-10-31。类型：AFK research。调查完成；用户后续的测试规则确认统一见[配置决议](003-agent-configuration.resolution.md)。

## 结论

1. Dify 传统 Agent 调试、Coze Studio 开源调试与 Copilot Studio 测试文档均提供同一测试会话中使用多轮上下文的直接证据。实际模型输入受历史轮数、token 或节点 Memory 配置约束，不能把可见记录等同于无限完整上下文。
2. 历史上下文与配置生效时机是两项独立规则。Copilot Studio 的 GitHub Copilot harness 明确当前 turn 用旧配置、下一 turn 用新配置，无需新会话；Dify 和 Coze 的源码也支持每次测试请求组合当前配置与会话历史。Coze 使用已自动保存草稿，不据此改变本项目“不自动保存草稿”的既定决定。
3. 配置修改不必一律清空历史，也没有统一的跨产品保证。Dify 部分编排修改提示重置；Coze 尚未穷尽所有编辑器主动清段行为；Copilot 标准测试面板在 Web app 与 Teams 宿主有不同保存后重置规则。Dify 新 Agent beta 的 Build mode Apply／Discard 清空构建对话，不能与传统 Agent 混用。
4. 显式重置、新建测试与继续原测试应分别定义；清模型上下文、删除历史、刷新后恢复和长期记忆是不同事实。折叠、页面导航及保留期限没有获得足以概括各产品的证据。
5. DeepSeek Harness、OpenClaw、Hermes、deer-flow 的本次补充核验属于运行时会话或配置绑定事实，未提供同类独立测试面板的完整证据，不能替代构建产品的直接证据。

## 资产与复核

- [智能体测试上下文与配置修改调查](../../../research/agent-test-context-and-config-changes.md)：官方来源、Dify 与 Coze 固定 commit 的前后端执行链、Copilot 模式差异及证据限制。
- 背景研究 agent 收集资料并写入报告；主 agent 核对 Copilot 两种 harness 的官方正文、Dify 的调试发送／覆盖配置／TokenBufferMemory 链、Coze 的 Playground 草稿标志／每次配置读取／历史输入链，以及 Dify 新 Agent beta 文档。
- 主 agent 补充联网核验本项目既定的四个样本；本机 deer-flow 参考目录不存在，未作本地源码验收。
- 仅进行文档与源码阅读，没有登录 SaaS 或执行真实模型／工具测试，没有实施产品代码或操作 Git。

## 对后续决策的影响

本次证据支持提出“保留当前测试上下文，下一次发送采用最新草稿，并提供显式清空重测”的修订建议。用户后续已接受该建议并修改历史保留边界；具体确认统一记录于[配置决议](003-agent-configuration.resolution.md)，不由研究票据重复维护产品规则。
