# 智能体模块的本地 Markdown tracker

沿用[仓库 issue tracker](../../agents/issue-tracker.md)及既有 Wayfinder 地图惯例。

首版 12 张已完成的开发票见[实施索引](implementation/index.md)，下方约定适用于规划地图及其六张决策票。

## Wayfinding operations

- `map.md` 是唯一地图；`tickets/` 中非 `.resolution.md` 文件为子票据。front matter 使用 `id`、`title`、`parent` 表示稳定身份、名称与所属地图。
- 仅使用 `wayfinder:` 标签；`mode` 为 AFK 或 HITL；`status` 为 open 或 closed。工作前填写 `assignee`，`null` 表示未认领。
- 本地文件无原生依赖关系，以 `blocked_by` 表示。先创建票据，再单独填写依赖，均使用实际已存在的身份。
- frontier 是 open、未认领且所有阻塞票据已 closed 的子票据，按文件名排序；地图不重复列出开放票据。
- 票据保存问题，结论写入同名 `.resolution.md`；关闭票据时增加 `resolution`，地图只加入标题链接及一句摘要。
- HITL 决策须经用户实际参与；调查事实与助手建议不能替代确认。建图阶段仅 research 可结案；每次最多解决一个非 research 票据。
- 研究资料写入 `docs/research/`，代码现状写入本 effort 的 `baseline.md`。用户禁止擅自操作 Git，因此本 effort 不创建或推送研究分支。
- closed 只代表规划决策完成，不表示功能已经开发或测试通过。移出范围的票据关闭后只链接在地图 Out of scope。

