# LangGraph checkpoint 配置边界

核查日期：2026-11-13。范围：LangGraph Python 库及 `AsyncSqliteSaver`；不包含 Agent Server 的托管持久化配置。

结论：checkpoint 相关选择分为 **saver 实例创建、每次执行的状态定位、执行持久化策略**。它们可以由项目统一组织，但不都是 database 连接参数。下文“官方事实”来自当前官网；“项目建议”是对本项目配置组织方式的判断。

## 官方事实：有哪些可配置内容

| 层次 | 内容 | 必需程度与含义 | 官方来源 |
|---|---|---|---|
| saver 创建 | 后端实现 | 先选择 saver 类型；当前关注 `AsyncSqliteSaver`，它把 checkpoint 存到 SQLite。后端选择通过 Python 实例体现。 | [AsyncSqliteSaver](https://reference.langchain.com/python/langgraph.checkpoint.sqlite/aio/AsyncSqliteSaver) |
| saver 创建 | `conn` / `conn_string` | 构造函数要求 `aiosqlite.Connection`；便捷工厂 `from_conn_string(conn_string)` 要求 SQLite 连接字符串，官方示例使用本地文件名。 | [构造函数](https://reference.langchain.com/python/langgraph.checkpoint.sqlite/aio/AsyncSqliteSaver)、[from_conn_string](https://reference.langchain.com/python/langgraph.checkpoint.sqlite/aio/AsyncSqliteSaver/from_conn_string) |
| saver 创建 | `serde` | 可选序列化器，默认使用 `JsonPlusSerializer`。`AsyncSqliteSaver` 构造签名为 `conn, *, serde=None`；其 `from_conn_string` 仅接收 `conn_string`，不能照搬 Postgres 示例向该工厂传 `serde`。 | [构造函数](https://reference.langchain.com/python/langgraph.checkpoint.sqlite/aio/AsyncSqliteSaver)、[from_conn_string](https://reference.langchain.com/python/langgraph.checkpoint.sqlite/aio/AsyncSqliteSaver/from_conn_string)、[Serializer](https://docs.langchain.com/oss/python/langgraph/checkpointers#serializer) |
| saver 创建 | 可选加密 | 通过 `serde` 注入 `EncryptedSerializer`；AES 工厂可读取 `LANGGRAPH_AES_KEY`，也可显式接收 key。普通自建 Python saver 不能仅凭设置环境变量就假定已经加密；需创建并注入序列化器。 | [Encryption](https://docs.langchain.com/oss/python/langgraph/checkpointers#encryption) |
| graph 装配 | `compile(checkpointer=...)` | 把已经创建的 saver 交给 graph；此处传实例，不是数据库配置字典。 | [Persistence quickstart](https://docs.langchain.com/oss/python/langgraph/persistence#quickstart) |
| 每次执行 | `configurable.thread_id` | 使用 checkpointer 执行时必须提供，用于定位 thread 的保存状态。它是运行身份，不是全局数据库配置。 | [Threads](https://docs.langchain.com/oss/python/langgraph/checkpointers#threads) |
| 按需状态定位 | `configurable.checkpoint_id` | 可选；读取某个历史 checkpoint 或 replay 时使用。正常读取最新状态、失败后续跑无需固定历史 ID。 | [Get state](https://docs.langchain.com/oss/python/langgraph/checkpointers#get-state)、[Choose how to continue a thread](https://docs.langchain.com/oss/python/langgraph/checkpointers#choose-how-to-continue-a-thread) |
| graph/子图定位 | `checkpoint_ns` | 根图是空字符串，子图使用如 `node_name:uuid` 的 namespace，嵌套时用 `\|` 连接；由 graph/子图执行层产生，通常不作为用户填写的静态设置。 | [Checkpoint namespace](https://docs.langchain.com/oss/python/langgraph/checkpointers#checkpoint-namespace) |
| 每次执行 | `durability` | graph 执行方法的独立参数，默认行为是 `"async"`；不是 `AsyncSqliteSaver` 构造参数。 | [astream reference](https://reference.langchain.com/python/langgraph/pregel/main/Pregel/astream) |

## 官方事实：durability 改变恢复保证

| 值 | 保存时机与代价 |
|---|---|
| `sync` | 下一步开始前完成 checkpoint 写入，持久化保证较强，也增加等待。 |
| `async`（默认） | 写入与下一步执行重叠；进程崩溃时存在最近 checkpoint 尚未写完的窗口。 |
| `exit` | 执行结束、报错或人工 interrupt 时保存；执行中进程崩溃无法依靠中间状态恢复。 |

来源：[Python durability modes](https://docs.langchain.com/oss/python/langgraph/checkpointers#durability-modes)、[astream 默认值](https://reference.langchain.com/python/langgraph/pregel/main/Pregel/astream)。这些是框架的执行策略，不等于 SQLite 数据库本身的底层耐久性配置；本文不扩展讨论数据库调优。

## 官方事实：AsyncSqliteSaver 没有现成 TTL 配置项

当前官方构造签名只有 `conn` 和可选 `serde`，`from_conn_string` 只有 `conn_string`，没有 `ttl`、`retention_days` 或“保留最近 N 个 checkpoint”等参数。API 列出了线程删除方法，但不能据此推导出已内建定时过期。若项目需要历史保留期限，应单独设计清理策略；不能把其他 saver 或 Agent Server 的 TTL 功能泛化到当前 SQLite saver。[AsyncSqliteSaver 参数与方法](https://reference.langchain.com/python/langgraph.checkpoint.sqlite/aio/AsyncSqliteSaver)、[from_conn_string 参数](https://reference.langchain.com/python/langgraph.checkpoint.sqlite/aio/AsyncSqliteSaver/from_conn_string)。

## 项目建议：合并配置时保留语义层次

2026-11-13 用户确定应用配置为 `"storage": {"path": ".shikigen/data/shikigen.db", "type": "sqlite"}`。
当前只支持 SQLite，聊天数据与 checkpoint 共用此路径；测试需要内存 checkpoint 时显式注入 saver。
下列分层用于理解官方参数，并不要求把每项都暴露为应用配置。

- 存储连接层承载 SQLite 文件路径／连接，以及未来确有需要的后端选择。
- checkpoint 能力层可承载序列化／加密策略；`durability` 属于执行策略，可以提供项目默认值，但应在执行入口应用。
- `thread_id`、`checkpoint_id`、`checkpoint_ns` 留在执行／恢复上下文，不作为固定数据库配置。
- 本次查阅的官方 Python 文档与 API 使用构造参数和调用参数，没有给出统一的应用 JSON 配置 schema。`storage`、`database_path`、`checkpoint_backend` 等键名及分组方式是项目自己的配置契约，不能称为 LangGraph 官方配置项。

## 本地对照

主 agent 本次核对的安装版本为 `langgraph==1.2.9`、`langgraph-checkpoint==4.1.1`、`langgraph-checkpoint-sqlite==3.1.1`。本地 `AsyncSqliteSaver` 的构造与工厂签名同上，也没有 TTL 构造参数。

`core/loop.py:113` 起的 `agent.astream_events(..., version="v3")` 没有显式传入 `durability`。已安装 `pregel/main.py` 的 `_apregel_stream_v3()` 将参数转给 `self.astream()`；`_defaults()` 的最终回退值是 `async`。因此项目当前实际采用默认 `async`，没有显式选择 `sync` 或 `exit`。这些是本地调用链证据；[官方 astream 默认值](https://reference.langchain.com/python/langgraph/pregel/main/Pregel/astream)也与其一致。

本次仅新增研究文档，未修改代码或测试，未执行 Git 操作；文档只检查文字、链接与配置层次一致性，不运行测试。
