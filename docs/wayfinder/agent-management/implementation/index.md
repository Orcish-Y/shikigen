# 智能体管理实施索引

12 张开发票均已完成。这里保留各票正文、验收项和 Comments；[开发指南](../README.md)汇总最终行为，[验证与复现](../validation.md)汇总阶段结果。开发前的六张规划票仍在 [决策地图](../map.md)下。

| 开发票 | 直接依赖 | 交付及后续调整 | 对应提交 |
| --- | --- | --- | --- |
| [01 内置智能体与历史会话](01-builtin-agent-history.md) | 无 | 纳入内置助手，补齐旧会话归属，配置落到 `agent_library` | `c46456e` |
| [02 基础配置与运行生效](02-edit-agent-configuration.md) | 01 | 编辑与版本校验，按运行装配，清空系统指令生效 | `ee5b395` |
| [03 新建、复制与开聊](03-create-copy-and-select-agent.md) | 02 | 可复制和指定智能体开聊，固定会话归属；08 调整创建回包为仅 ID | `0fafcd1` |
| [04 默认与启停](04-default-agent-and-availability.md) | 03 | 默认选择、可用性限制与历史可读，写接口成功后由列表接口重新读取 | `17f9ff8` |
| [05 工具选择与稳定引用](05-tool-selection-and-stable-references.md) | 03 | 共享工具目录，按稳定标识装配工具，显示来源和类型 | `dc469f1` |
| [06 按最新配置恢复审批](06-resume-with-latest-configuration.md) | 05 | 沿用原 Run 和 checkpoint，区分不兼容与暂不可用 | `ce371d1` |
| [07 固定子智能体](07-fixed-subagent-capabilities.md) | 06 | 单层 general／bash、独立模型和工具配置、按实际执行者审批与恢复。[实现说明](../fixed-subagent-implementation.md) | `344a679` |
| [08 删除与历史保留](08-delete-agent-and-retain-history.md) | 04、06 | 运行中阻止删除，待审批先取消，软删除保留会话归属。[删除设计](../agent-deletion-development.md) | `d7b19e9` |
| [09 草稿临时多轮测试](09-draft-multiturn-test.md) | 03 | 私有内存 SQLite、内存 checkpoint、可收起的多轮抽屉。[实现说明](../draft-test-implementation.md) | `f82b2e2` |
| [10 测试工具、审批与停止](10-test-tools-approvals-and-stop.md) | 07、09 | 复用正式聊天的工具卡、审批、SSE 与停止，补齐清空流程。[实现说明](../draft-test-tools-development.md) | `3925a8c` |
| [11 离开编辑与清理](11-editor-exit-and-test-cleanup.md) | 10 | 确认离开后清理，窗口隐藏保留测试，进入页面时一次请求补清。[实现说明](../editor-exit-development.md) | `085626c` |
| [12 跨尺寸操作验收](12-responsive-end-to-end-workflows.md) | 08、11 | 四种视口完成操作闭环，补齐桌面启停请求的 PATCH 预检。[实现说明](../responsive-workflow-development.md) | `0626adc` |

## 共同验收约定

原票引用的共同约定保存在[发布与进度记录](../../../archive/2026-12-09/agent-management/task-index.md#共同验收约定)。继续开发时可从[公开 API、DOM 与桌面用例](../validation.md#按改动选验证入口)挑选验证范围。需要查最初的用户故事和验收矩阵时，进入[历史规格](../../../archive/2026-12-09/agent-management/PRD.md)。
