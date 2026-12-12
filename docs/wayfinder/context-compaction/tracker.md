# 上下文压缩的本地 Markdown tracker

沿用[仓库 issue tracker](../../agents/issue-tracker.md)。

## Wayfinding operations

- `map.md` 是地图，`tickets/` 中的票据以 front matter 的 `id` 标识，`parent` 指向地图。
- 票据只使用 `wayfinder:` 标签，`mode` 为 HITL 或 AFK，`status` 为 open 或 closed。处理票据前填写 `assignee`，空值表示未认领。
- `blocked_by` 使用已有票据的 `id`。可处理的票据为开放、未认领且阻塞票据全部关闭的票据，按文件名排序。
- 票据正文保存问题。决议追加到同名 `.resolution.md`，在票据中填入 `resolution` 并关闭，然后把标题链接和一句结论加到地图。
- HITL 决策由用户参与确认。地图建立后每次最多解一张非研究票。关闭规划票据表示决策已确认。
