# 智能体管理文档整理记录

整理于 2026-12-09，代码基线 `0626adc`。接手开发先读[智能体管理开发指南](../../../wayfinder/agent-management/README.md)，按[验证与复现](../../../wayfinder/agent-management/validation.md)查验收范围。以下资料保留规划和开发时的原始记录。

| 本地原位置 | 长期资料 |
| --- | --- |
| `.scratch/agent-management/PRD.md` | [首版历史规格](PRD.md)，含用户故事、配置与生命周期决议、验收矩阵 |
| `.scratch/agent-management/issues/README.md` | [发布与进度记录](task-index.md)，含拆票依赖、共同验收约定和实施日志 |
| `.scratch/agent-management/issues/01–12` | [实施索引](../../../wayfinder/agent-management/implementation/index.md)，含各票正文、验收清单、Comments 与对应提交 |
| `.scratch/agent-management/verification/` | [验证摘要和复现入口](../../../wayfinder/agent-management/validation.md)，原始日志、报告、截图和临时构建留在本机 |
| `.scratch/agent-management/overscope-20261105/` | 早期隔离工作保留原位置，根目录入口说明其用途；里面的快照和补丁按当时阶段阅读 |

旧 PRD 和发布索引中的 `ready-for-agent` 是发布时状态，12 张实施票在交付时均为 `done`。原需求与后续 Comments 有差异时，从开发指南跳转到对应实现记录核对。相对链接已调整至长期位置；本机证据用原路径标出。原 scratch 入口保留跳转，便于从旧会话提到的路径继续查阅。
