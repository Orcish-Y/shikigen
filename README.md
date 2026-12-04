# Shikigen Agent

文档：[总导航](docs/README.md) · [工作文档](docs/project.md) · [调查与技术参考](docs/research/README.md) · [学习记录](learning-records/)

## 项目结构

- `packages/harness/shikigen/`：框架包，包含 Agent、执行 Loop、运行时、工具和 middleware，使用 `shikigen.*` 导入。
- `app/`：应用层，包含 FastAPI 服务器，依赖 `shikigen`。
- `app/routes/thread.py`：会话列表、创建会话、会话历史消息。
- `app/routes/run.py`：发起流式运行、查询运行消息；SSE 事件编码位于 `app/run_contract.py`。
- `packages/harness/shikigen/persistence/`：会话、运行与事件的 SQLite 持久化。
- `packages/harness/shikigen/checkpoint/`：Graph checkpoint 与连接管理。
- `packages/harness/shikigen/runtime/`：共享运行环境，包含装配、生命周期、会话与 Run 管理；对外入口为 `Runtime`、`open_runtime()`、`assemble_runtime()`。
- `frontend/`：React + TypeScript + Tauri 桌面工作台框架；[运行说明](frontend/README.md)、[设计规范](frontend/design.md)。Windows 桌面就绪后接入真实 HTTP/SSE；直接浏览器访问保留示例预览。桌面托管与验收见 [Windows 生命周期](docs/windows-backend-lifecycle.md)。
- `tests/`：测试。

框架包内部按职责组织：

```text
shikigen/
├── __init__.py       # 公共 Python 导出
├── app_config.py     # 配置模型与加载
├── core/            # Agent 组装、工具注册、审批规则、Loop 与 Graph 适配
├── runtime/         # 会话、持久 Run、审批、执行协调、装配与 CLI
├── contracts/       # 消息、事件、Run 状态及流载荷的数据模型
├── persistence/     # SQLite 事务和读写
├── checkpoint/      # Graph checkpoint 存取
├── tools/           # 内置工具、HTTP／Python／MCP 能力及统一调用调度
├── middleware/      # Agent middleware
├── callback_handler/ # 模型回调与 token 统计
└── utils/           # 通用辅助函数
```

`core` 负责一次 Agent 执行，不依赖 `runtime` 或业务数据库；`runtime`
将执行与 `persistence` 组合成可持续查询、取消和恢复的 Run。
共享数据模型放在 `contracts`，存储层不再导入 runtime。
`core/approval.py` 集中工具审批策略、middleware 构建和人工决策校验；
runtime 负责审批对应的 Run 状态检查、持久化与恢复执行。
`core/stream.py` 实现内存广播，`contracts/stream.py` 定义其载荷；
`contracts/events.py` 定义事件内容，`runtime/run_events.py` 负责接入与写入协调。
旧的纯内存 `RunManager` 位于 `core/run_manager.py`，供 `run_agent_loop()` 使用；
持久运行使用 `runtime.runs.RunService`。

工具相关代码按职责分布，后续开发沿用以下归属：

```text
tools/
  builtin/                 # add、filesystem、time、web 等 Agent 内置工具
  http/
    execution.py           # HTTP 请求执行
    openapi_import.py      # OpenAPI 解析、预览及 HTTP 定义转换
    openapi_schema.py      # 内部引用及请求 schema 转换
    openapi_auth.py        # 来源认证方案和绑定完整性
  python/
    execution.py           # Python 工具执行
    worker.py              # Python 子进程入口
  mcp/
    execution.py           # MCP 工具调用
    sessions.py            # MCP 连接会话
    http_transport.py      # MCP HTTP 传输
  executor.py              # 校验、超时预算及按 kind 分发
  tool_instance.py         # 按稳定 ID 调用最新保存定义的 BaseTool 封装
core/
  tool_registry.py         # ToolRegistry 集合、去重与筛选
  tool_assembly.py         # 内置工具及启动配置中的 MCP 工具组装
  subagents.py             # 子 Agent 创建与 task 工具
  mcp_loader.py            # 将启动配置中的 MCP 工具转换为 LangChain BaseTool
```

`open_runtime()` 为工具目录准备内置工具注册表，并向运行时工厂注入工具库。
工厂使用当前工作区的内置工具和工具库，按智能体保存的引用装配工具。
直接调用 `create_lead_agent()` 且省略工具引用和注册表时，
`core.tool_assembly.create_agent_tool_registry()` 会装配内置工具和启动配置中的 MCP 工具。
`tools/tool_library.py` 负责持久工具的管理、发现与测试协调，并组装
`tools` 中的执行器和各类型适配器；执行器与适配器不反向依赖 runtime。
共享定义和执行协议仍归 `contracts`，源码与配置存取仍归 `persistence`。
迁移后的内部模块直接使用上述路径，不保留旧路径的兼容导出。
本次目录归属及后续工具票据使用规则见[工具模块布局](docs/wayfinder/tools-workflow/tool-module-layout.md)。

已保存工具可通过 `runtime.tool_library.get_tool()`、`build_tools()`、`execute_tool()`
按稳定 ID 读取、装配或直接执行；普通消费者不需要创建 Agent 或 Run。
装配的工具支持同步 `invoke()` 和异步 `ainvoke()`；同步脚本使用
`shikigen.tools.tool_library.open_sync_tool_library()` 管理后台循环及资源关闭，
与异步入口 `ToolLibrary` 位于同一模块。
完整结果、重新校验和非 LLM 字段传递见[复用接口](docs/wayfinder/tools-workflow/stable-id-consumer-reuse.md)。
后续工具开发从[工具库开发指南](docs/wayfinder/tools-workflow/README.md)进入，按主题查当前契约、14 张开发票及验证记录；页面继续参照工具原型。

公共导入 `from shikigen import create_lead_agent, execute_agent_loop` 和
`from shikigen.runtime import open_runtime` 保持不变。
`create_lead_agent()` 返回 `RunAgentAssembly`，直接调用方通过 `.agent` 获取执行图。
直接引用旧内部模块的代码
需改用 `shikigen.core.*` 或 `shikigen.contracts.*`；例如
`shikigen.loop` 改为 `shikigen.core.loop`，`shikigen.runtime.run_state`
改为 `shikigen.contracts.runs`，`shikigen.runtime_context` 改为 `shikigen.core.context`。

根项目通过 uv workspace 依赖 `shikigen-harness`；`uv sync` 会以 editable 模式安装框架包。
以下命令均在项目根目录执行；默认配置 `config.json` 和运行数据路径相对于当前工作目录。

配置中的 `workspace_root` 指定内置文件工具的工作区，例如
`"workspace_root": "C:/code/my-project"`。缺省为 `"."`；相对路径以创建工具时的
进程工作目录为准，也支持 `~`。根目录必须已经存在且为目录。
每次创建工具集合都会绑定独立的绝对根目录，后续切换进程工作目录不改变工具归属。
`read_file`、`write_file`、`list_dir`、`grep` 的路径检查和 `bash` 的执行目录共用该根目录；
shell 设置执行目录不提供 sandbox，MCP 工具仍使用各自配置。

Python 调用方可从 `shikigen.core.tool_assembly` 导入
`create_builtin_registry(workspace_root)`，或从
`shikigen.tools.builtin` 导入 `create_filesystem_tools(workspace_root)` 获得五个文件工具。
原来的全局文件工具导出已移除；通过返回工具的 `name` 获取所需工具。
`open_runtime()` 与 `create_lead_agent()` 的默认工具装配均使用配置中的工作区；
显式注入 registry 时沿用其中工具，子 Agent 继承工具集合时沿用同一工作区。

## 运行测试

```bash
uv run python -m unittest discover -s tests
```

## 独立运行 Agent

安装 harness 后，无需启动 FastAPI 即可运行并持久化一次对话：

```bash
uv run python -m shikigen.runtime --config config.json '你好'
```

沿用会话可传入 `--thread-id`。此命令需要配置中模型和 MCP 对应的环境变量；
若使用 `.env`，可在 `uv run` 后添加 `--env-file .env`。
Python 调用方通过 `from shikigen.runtime import open_runtime` 打开异步上下文，
使用 `runtime.threads` 和 `runtime.runs` 操作会话与运行；退出上下文时回收后台任务和存储连接。
旧的 `app.run` CLI 入口已迁移至 `shikigen.runtime`。

`runtime/runs.py` 中的 `RunService` 负责运行请求和执行协调。
`runtime/run_transitions.py` 中的 `RunTransitions` 负责创建、结算、取消和审批恢复等持久状态变更。
这些操作通过 `ChatStore.transaction()` 将状态检查、状态更新与相关事件一起提交。
事件写入统一经过 `runtime/run_events.py`：生命周期操作调用
`RunEventIngestor.write_in_transaction()` 使用已有事务，完整消息通过
`ingest_message()` 接入。事件层不决定 Run 状态，不自行提交调用方的事务；
只有提交成功后才广播。SQL、序号分配和回滚留在 persistence。

## 启动 Web 服务器

先在项目根目录安装依赖：

```bash
uv sync
```

在项目根目录创建 `.env`，配置模型和 MCP Server 所需的环境变量。当前 `config.json` 启用了 GitHub MCP，因此至少需要提供：

```dotenv
GITHUB_TOKEN="Bearer github_pat_xxx"
```

请将示例值替换为真实 token。`.env` 已被 `.gitignore` 忽略，不要把密钥提交到 Git。

以开发模式启动 FastAPI，监听本机的 `8000` 端口：

```bash
uv run uvicorn app.server:app \
  --env-file .env \
  --host 127.0.0.1 \
  --port 8000 \
  --reload
```

等待终端显示 `Application startup complete` 后，可以打开：

- API 文档：<http://127.0.0.1:8000/docs>
- OpenAPI 定义：<http://127.0.0.1:8000/openapi.json>

启动过程中会初始化配置、MCP 工具、模型、SQLite checkpointer 和 agent。
请确保 `config.json` 以及模型所需的环境变量已经配置完成。

如果启动时出现下面的错误：

```text
AppConfigError: Config field "..." requires missing environment variable "GITHUB_TOKEN"
```

请确认 `.env` 中已经定义该变量，并且启动命令包含 `--env-file .env`。

### 测试接口

创建一个新的 thread：

```bash
curl -X POST http://127.0.0.1:8000/api/threads
```

复制响应中的 `thread_id`，然后发送一条消息并消费 SSE 事件流：

```bash
curl -N \
  -X POST http://127.0.0.1:8000/api/threads/<thread_id>/stream \
  -H "Content-Type: application/json" \
  -d '{"message":"你好，请介绍一下自己"}'
```

`curl -N` 关闭输出缓冲。响应类型是 `text/event-stream`，每帧包含 `event:` 和
`data:`，以空行结束。只有 `metadata`、`delta`、`event`、`error` 四类事件：

- `metadata`：Thread／Run 身份、运行状态，可携带 usage。
- `delta`：携带预留 seq 和 message_id 的文本增量，field 表示 content 或 reasoning；当前 Loop 输出 content。
- `event`：已提交完整事实，category 区分 message／lifecycle，payload 保存内容。
- `error`：观察失败；Run 执行失败由 lifecycle 事实表达。

同一 Thread 已有 running 或 interrupted 的 Run 时，请求返回 HTTP 409。
客户端按 seq 排序和合并预览；完整事实到达后覆盖同 seq 预览，重复事实按 seq 去重。
seq 可以有空洞；预留序号不表示完整消息已提交，也不能作为增量续传游标。
EOF 不表示运行成功，完成状态以 lifecycle 事实为准。

客户端断线后只关闭自己的订阅，Agent 继续执行并保存结果。使用
`GET /api/threads/{thread_id}/runs/{run_id}/stream` 可全量重建并跟随既有 Run，
不会重新执行 Graph；每次重连应新建客户端投影。目前不提供增量游标、SSE id 或
Last-Event-ID 恢复。也可通过
`GET /api/threads/{thread_id}/messages` 查询已保存的消息，或使用首帧 run_id 调用
`GET /api/threads/{thread_id}/runs/{run_id}/messages`。不要重发创建请求来恢复观察，
它会新建 Run。服务器关闭时会取消未结束的任务。

帧格式示例（省略中间的完整消息和生命周期事实）：

```text
event: metadata
data: {"thread_id":"thread-1","run_id":"run-1","status":"running"}

event: delta
data: {"seq":3,"message_id":"answer-1","field":"content","value":"你好"}

```

本入口是 POST，浏览器应使用 fetch 流式读取并解析 SSE 帧，不能直接用原生 EventSource
发送请求体。消息与观察约定见[项目开发参考](docs/project.md#消息与观察)。
Agent 和 Stream 发布协议无关内部事件，`app/run_contract.py` 负责投影和 SSE 编码。

### 允许容器或局域网访问

如果 Next.js 不在同一网络命名空间中，例如运行在另一个容器、WSL 外部或局域网设备上，使用：

```bash
uv run uvicorn app.server:app \
  --env-file .env \
  --host 0.0.0.0 \
  --port 8000 \
  --reload
```

`0.0.0.0` 是服务器的监听地址。前端请求时应使用宿主机的实际 IP 或域名，不能把 `0.0.0.0` 当作目标地址。

### 完整消息采集

Loop 顺序消费 LangGraph v3 原始事件：`GraphEventAdapter` 将根图 `messages` 转为文本预览、
将根图 `values` 转为完整消息候选。应用 `RunEventIngestor` 负责 seq 预留、持久化和提交后发布。
完整消息不再通过 middleware 保存；Graph 的 checkpoint 恢复职责保持不变。

存储统一配置为 `"storage": {"path": ".shikigen/data/shikigen.db", "type": "sqlite"}`。
SQLite checkpoint 与聊天记录共用 `storage.path`，当前 `storage.type` 仅支持 `sqlite`。
测试可在装配 Runtime 时显式注入内存 checkpoint。聊天与审批事实仍在
`run_events` 表，运行状态在 `runs` 表，LangGraph 保留原有 `checkpoints`、`writes` 表。

取消执行时先请求停止并等待 Graph 退出。Run 在自己的业务事务中保存尚无结果的工具调用、
审批失效与运行终态；checkpoint 通过 LangGraph SDK 独立保存执行状态和清理后的上下文。
正常完成、取消、执行失败与恢复失败后，只读核对本次 Run 的终态、审批和消息结果，
允许显示用的中止正文不进入模型上下文。校验发现差异会报告错误，保留两边已经提交的内容，
不会自动互相补写或回滚；差异未处理前拒绝开始新运行。
已完成的工具结果保持原样，未返回结果的调用记录为中止，不推断外部副作用已撤销。
旧 checkpoint 保留，新运行不承担旧运行的状态清理。

按钮取消与关闭应用统一使用执行句柄的 `abort_event`。正常关闭会取消仍在本地执行的 Run，
等待 Graph 退出并完成持久化收尾后，再关闭工具库和数据库；收尾不可写时保留已提交内容并记录错误。
