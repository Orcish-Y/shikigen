# 浏览器控制不可用排查

日期：2026-11-01。背景：调整本地智能体 HTML 设计稿时，浏览器工具无法用于视觉检查。本文只记录排查与来源，没有安装 MCP、修改系统/浏览器权限、重启应用或更改工具包。

## 本次实际证据

1. `cua.getState()` 能枚举原生应用，包括 Edge 和项目窗口，但 `browsers` 为空，错误为 `The browser access host is unavailable`。
2. 选择该次枚举返回的 Edge 窗口后，工具报告无法以足够置信度识别 Windows 浏览器当前网址，因此停止本轮 Computer Use。
3. 后续只读 `cua.listBrowsers()` 仍返回相同宿主不可用错误。
4. 本地已安装浏览器服务源码中，相同错误在缺少宿主访问管道或验证身份时抛出，发生在尝试连接浏览器宿主之前。这里只读取了错误分支，没有修改或绕过校验；未能直接检查该 CUA 实例的有效环境，因此不能认定本机一定缺失哪个字段。
5. 项目 HTML 可以由文件工具读取，没有出现文件访问被拒绝。当前证据不足以归因为工作区文件权限不足。

## 公开报告与边界

| 来源 | 观察 | 适用边界 |
| --- | --- | --- |
| [OpenAI 官方 Computer Use 文档](https://learn.chatgpt.com/docs/computer-use) | 设置中分别管理插件服务、skill、应用访问与已连接的浏览器；本地网页优先使用内置浏览器。文件/命令沙箱与应用访问权限是不同控制面。 | 文档没有给出本次 exact error 的通用修复。 |
| [openai/codex #57641](https://github.com/openai/codex/issues/57641) | Windows 终端 CLI 的同名宿主错误；后续也有 VS Code 扩展复现，同机桌面会话可用而外部会话失败。 | 用户报告，不证明本机根因；部分评论的降级方案不作为推荐修复。 |
| [openai/codex #58331](https://github.com/openai/codex/issues/58331) | CLI 中浏览器插件已安装且使用完全访问仍失败；桌面新会话正常；记录了宿主连接信息缺失的排查线索。 | macOS 案例，已按重复问题关闭；关闭不表示缺陷已经修复。 |
| [openai/codex #51524](https://github.com/openai/codex/issues/51524) | Windows Chrome/Edge 无法确认当前网址；评论中存在官方扩展通道可用、原生窗口通道仍失败的案例。 | 扩展是另一条受支持通道，并非已验证的统一修复。 |
| [openai/codex #54989](https://github.com/openai/codex/issues/54989) | 浏览器开关与会话实际能力不一致；部分用户完全退出并重开桌面应用后恢复，也有人未恢复。 | 此处原始错误是设置禁用，与本次宿主错误不同；重启只能视为低成本排查步骤。 |

## 建议顺序

1. 在桌面应用检查 Browser 与 Computer Use 设置，以及官方浏览器扩展是否已连接。不要用“项目 Full Access 已开”代替浏览器连接检查。
2. 保存当前工作后，在桌面应用新建本地会话，仅测试枚举浏览器。必要时完全退出并重开桌面应用，再进行一次只读检查。此处未替用户重启或关闭任何会话。
3. 若主要目的是预览与验证项目本地 HTML，可考虑独立的微软 [Playwright MCP](https://github.com/microsoft/playwright-mcp)。它提供导航、DOM 快照、截图与调整视口等能力，仓库直接提供 Codex 配置方法；可启动独立浏览器上下文访问本地开发页面。
4. Skill 提供操作流程，不能单独补齐浏览器宿主服务。当前缺少的是可用的控制通道，优先修复现有连接或配置适合本地开发的 MCP，无需为此另装提示词类 skill。

Playwright MCP 是可选的新通道，不是对 CUA 安全校验的修改。用户目前只表示可以考虑安装，尚未授权安装；本文不代表已配置或可调用。公开报告截至调查时没有建立可确保修复本机问题的通用方案。

## 后续复测：用户自行新增 MCP

用户随后自行添加了 `edge-browser`，当前会话已能发现其页面导航、快照、截图等工具。实际调用标签页列表时，服务报错：Chrome 默认用户目录中没有找到 Playwright Extension，尚未取得任何页面快照或截图。

只读检查该服务配置确认：使用 `npx` 启动 Playwright MCP，开启了 `--extension`，未指定 `--browser` 或浏览器可执行文件。服务名称本身不会把目标切换为 Edge。这次失败已经有明确的扩展依赖/浏览器选择线索，不等同于先前 CUA 的宿主不可用错误。

针对本地设计稿，可考虑移除 `--extension`，选择 `--browser msedge --isolated` 启动独立 Edge 会话，再重连 MCP。微软[官方参数说明](https://github.com/microsoft/playwright-mcp#configuration)列出了这几个选项。本轮只检查连接与配置，没有替用户修改全局配置或安装浏览器扩展。

## 用户授权后的配置修改

用户随后明确要求修改。已只修改 `C:/Users/Orcs0/.codex/config.toml` 的 `mcp_servers.edge-browser` 启动参数：

```toml
args = ["-y", "@playwright/mcp@latest", "--browser", "msedge", "--isolated"]
```

原参数为 `-y @playwright/mcp@latest --extension`。修改前在同目录建立 `config.toml.edge-browser-2026-11-01T15-12-27-905Z.bak`；写入后回读核对成功，其他配置内容保持一致。没有读取或打印凭证值，也没有安装扩展或改变浏览器权限。

修改后调用现有 MCP 的标签页列表，仍返回 Chrome 的扩展未安装错误，表明当前连接尚未加载新的启动参数。当前可用工具没有重载该 MCP 的接口；未终止任何共享进程。需要重连 `edge-browser` 服务或重新启动使用该服务的 Codex 会话后再测，尚不能报告浏览器已恢复。

## 重启后：初始化握手超时与启动入口修正

- 用户重启后，当前会话没有挂载 `edge-browser` 工具。对该服务的连接检查明确返回初始化握手在约 30 秒后超时；配置检查确认服务启用、参数为独立 Edge，且 Edge 可执行文件存在。
- `npx -y @playwright/mcp@latest --version` 最终成功，版本为 0.0.84，完整启动耗时 26.3 秒；对应 npm 日志中的包元数据请求仅约 1.057 秒，不能将全部耗时归因于网络下载。
- 初次通过 `cmd /c npx` 的临时探针在初始化前以退出码 1 结束，未取得握手结果；它不是浏览器验收。改为已安装 Node/npm 的直接入口后，真实 MCP 初始化和 `tools/list` 在约 1.93 秒完成，返回 25 个工具，包含导航和截图，stderr 为空。没有调用浏览器操作。
- 为使用已验证的启动方式，将该服务 `command` 改为本机已安装的 `node.exe` 绝对路径，`args` 前置对应 `node_modules/npm/bin/npx-cli.js`；保留 `-y @playwright/mcp@latest --browser msedge --isolated`。同时仅为该服务设置 `startup_timeout_sec = 120`，该选项见 [OpenAI 官方 MCP 配置说明](https://learn.chatgpt.com/docs/extend/mcp)。
- 修改前备份为 `config.toml.edge-startup-2026-11-01T15-17-26-872Z.bak`，其他配置段未修改。读取保存后的实际配置再次握手，1.46 秒完成初始化、1.47 秒取得 25 个工具，stderr 为空。
- 当前 Codex 会话仍缓存先前的 30 秒初始化失败，尚未挂载浏览器工具；配置修正与独立握手成功不等于页面读取或截图成功。需要重连该服务或重启当前 Codex 会话后继续页面验证。
- 当前是独立 Edge 模式，浏览器扩展显示没有客户端与此模式相符；本轮没有配置或使用扩展连接令牌。

临时检查与配置修改脚本保存在 `.scratch/browser-access/`；仅用于本地排查，不属于产品代码。

## 再次重启后的结果：浏览器已可用

用户再次重启 Codex 后，当前会话成功挂载 `edge-browser` 浏览器工具。实际标签页枚举成功，随后完成导航、调整 1440 × 900 视口、页面结构读取、DOM 尺寸测量和截图保存。这次已经验证实际浏览器页面操作，超出了此前只有握手和工具列表成功的范围。

最初在沙箱内启动的本地预览服务无法被宿主 Edge 访问，导航报 `ERR_CONNECTION_TIMED_OUT`；停止该临时进程后，在宿主环境重新运行相同的回环地址服务，页面导航成功。服务只绑定 `127.0.0.1`，只提供这份预览 HTML 及其本地 Logo，没有开放项目其他文件。

页面标题为 `shikigen · 智能体预览 · 调整版`，主导航和列表实测为 64px / 256px，无横向溢出，Logo 加载成功。截图：`.scratch/browser-access/screenshots/agent-preview-1440x900.png`。控制台只观察到临时服务的 favicon 404；没有页面脚本报错。没有使用或保存扩展连接令牌。
