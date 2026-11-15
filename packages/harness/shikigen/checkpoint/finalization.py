"""通过 SDK 独立保存 Graph 结束快照；不访问 Run、消息事件或聊天事务。"""

from typing import Any, cast

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.base import (
  BaseCheckpointSaver,
  CheckpointMetadata,
  empty_checkpoint,
)
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph.message import add_messages

from shikigen.checkpoint.reader import checkpoint_messages, read_checkpoint
from shikigen.contracts.messages import make_tool_interruption_result


async def finish_checkpoint(
  checkpointer: BaseCheckpointSaver | None,
  *,
  thread_id: str,
  run_id: str,
  status: str,
) -> None:
  """Graph 退出后保存无待执行任务的新快照，由 SDK 自行提交。

  仅使用 Graph 自身消息补齐未返回调用；不从业务历史补写状态。
  同一 Run 与结束状态的成功重试不重复保存。
  """
  if checkpointer is None:
    return
  snapshot = await read_checkpoint(checkpointer, thread_id)
  if snapshot is None:
    # 装配失败或执行开始前取消，可能尚未产生任何图状态。
    return
  if (
    snapshot.metadata.get("run_id") == run_id
    and snapshot.metadata.get("run_status") == status
  ):
    return
  messages = checkpoint_messages(snapshot)
  result_ids = {
    message.tool_call_id for message in messages if isinstance(message, ToolMessage)
  }
  messages = cast(
    list[Any],
    add_messages(
      messages,
      [
        make_tool_interruption_result(call, status)
        for message in messages
        if isinstance(message, AIMessage)
        for call in message.tool_calls
        if call["id"] not in result_ids
      ],
    ),
  )
  checkpoint = empty_checkpoint()
  checkpoint["channel_values"] = {
    channel: value
    for channel, value in snapshot.checkpoint["channel_values"].items()
    if not channel.startswith(("__", "branch:"))
  }
  checkpoint["channel_values"]["messages"] = messages
  checkpoint["channel_versions"] = {
    channel: checkpointer.get_next_version(None, None)
    for channel in checkpoint["channel_values"]
  }
  metadata = cast(
    CheckpointMetadata,
    {
      "source": "update",
      "step": snapshot.metadata.get("step", -1) + 1,
      "parents": snapshot.metadata.get("parents", {}),
      "run_id": run_id,
      "run_status": status,
    },
  )
  if isinstance(checkpointer, AsyncSqliteSaver):
    async with checkpointer.conn.execute("PRAGMA database_list") as cursor:
      databases = await cursor.fetchall()
    database_path = next(path for _, name, path in databases if name == "main")
    if database_path:
      # Graph 可被多个会话共用。收尾使用独立 SDK 连接，异常关闭仅回滚
      # 自己的写入，不能把未提交事务留给其他会话的 Graph。
      async with AsyncSqliteSaver.from_conn_string(database_path) as writer:
        writer.serde = checkpointer.serde
        await writer.aput(
          snapshot.config, checkpoint, metadata, checkpoint["channel_versions"]
        )
      return
  await checkpointer.aput(
    snapshot.config, checkpoint, metadata, checkpoint["channel_versions"]
  )
