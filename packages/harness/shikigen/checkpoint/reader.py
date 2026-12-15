"""读取 checkpoint，并合并快照与待写入的消息；不保存或修改 checkpoint。"""

from typing import Any, cast

from langchain_core.messages import RemoveMessage, ToolMessage, convert_to_messages
from langgraph.checkpoint.base import BaseCheckpointSaver, CheckpointTuple
from langgraph.graph.message import REMOVE_ALL_MESSAGES, add_messages


async def read_checkpoint(
  checkpointer: BaseCheckpointSaver, thread_id: str
) -> CheckpointTuple | None:
  return await checkpointer.aget_tuple(
    {"configurable": {"thread_id": thread_id, "checkpoint_ns": ""}}
  )


def checkpoint_messages(checkpoint_record: CheckpointTuple) -> list[Any]:
  """物化根快照与待合入的消息写入，工具结果使用稳定调用身份。"""
  messages: list[Any] = []
  updates: list[list[Any]] = [
    checkpoint_record.checkpoint["channel_values"].get("messages", [])
  ]
  for _, channel, write in checkpoint_record.pending_writes or []:
    if channel != "messages":
      continue
    pending_messages = convert_to_messages(
      write if isinstance(write, list) else [write]
    )
    # 整体替换只有写入根快照后才生效，收尾时跳过尚未提交的整批替换。
    if any(
      isinstance(message, RemoveMessage) and message.id == REMOVE_ALL_MESSAGES
      for message in pending_messages
    ):
      continue
    updates.append(pending_messages)
  for batch in updates:
    normalized = [
      message.model_copy(update={"id": f"tool-result:{message.tool_call_id}"})
      if isinstance(message, ToolMessage)
      else message
      for message in cast(list[Any], add_messages([], batch))
    ]
    messages = cast(list[Any], add_messages(messages, normalized))
  return messages
