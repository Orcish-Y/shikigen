"""只读核对 Run 的持久事件，以及已独立提交的 checkpoint。"""

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.base import BaseCheckpointSaver

from shikigen.checkpoint.reader import checkpoint_messages, read_checkpoint
from shikigen.contracts.messages import message_content, message_identity
from shikigen.contracts.runs import InvalidRunState, RunNotFound, RunStatus
from shikigen.persistence import ChatStore


class RunCheckpointMismatch(InvalidRunState):
  """Run 与 checkpoint 的结束标记、消息或待执行状态不匹配。"""


async def validate_run_checkpoint_consistency(
  store: ChatStore,
  checkpointer: BaseCheckpointSaver | None,
  *,
  thread_id: str,
  run_id: str,
) -> None:
  """仅核对本次 Run 的终态与业务消息，允许显示用的中止正文不在图中。"""
  run = await store.get_run(run_id, thread_id)
  if run is None:
    raise RunNotFound("Run not found")
  if not RunStatus(run["status"]).terminal:
    return
  if checkpointer is None:
    return
  snapshot = await read_checkpoint(checkpointer, thread_id)
  if snapshot is None:
    if run["status"] == "completed":
      raise RunCheckpointMismatch(f"Run {run_id} 已完成但没有 checkpoint")
    return  # Graph 尚未启动就失败或取消，可以没有快照。
  if (
    snapshot.metadata.get("run_id") != run_id
    or snapshot.metadata.get("run_status") != run["status"]
  ):
    raise RunCheckpointMismatch(f"Run {run_id} 与 checkpoint 的结束标记不匹配")
  if snapshot.pending_writes or any(
    channel.startswith(("__", "branch:"))
    for channel in snapshot.checkpoint["channel_values"]
  ):
    raise RunCheckpointMismatch(f"Run {run_id} 结束后 checkpoint 仍有待执行任务")
  messages = checkpoint_messages(snapshot)
  graph_by_key = {
    message_identity(content)[1]: content
    for message in messages
    if isinstance(message, (HumanMessage, AIMessage, ToolMessage))
    for content in (message_content(message),)
  }
  events = await store.list_run_events(thread_id, run_id)
  history_by_key = {
    event["event_key"]: event["content"]
    for event in events
    if event["category"] == "message"
  }
  for key, content in history_by_key.items():
    if content["type"] == "ai" and content.get("generation_status") != "complete":
      continue  # 中止正文只用于展示，不要求进入模型上下文。
    graph_content = graph_by_key.get(key)
    if graph_content is None:
      if content["type"] == "human" and run["status"] != "completed":
        continue  # 本次入口可能在 Graph 启动前已被业务侧接收。
      raise RunCheckpointMismatch(f"Run {run_id} 的消息 {key} 不在 checkpoint 中")
    if (
      content["type"] == "tool"
      and "artifact" not in content
      and graph_content.get("artifact") is None
    ):
      graph_content = {
        name: value for name, value in graph_content.items() if name != "artifact"
      }
    if graph_content != content:
      raise RunCheckpointMismatch(f"Run {run_id} 的消息 {key} 与 checkpoint 不一致")
  # 以本次入口消息为界核对图中新增事实，避免把旧 Run 历史重新归属。
  entry_ids = {
    content["message_id"]
    for content in history_by_key.values()
    if content["type"] == "human"
  }
  is_current_run = False
  for message in messages:
    if isinstance(message, HumanMessage) and message.id in entry_ids:
      is_current_run = True
    if not is_current_run or not isinstance(message, (AIMessage, ToolMessage)):
      continue
    _, key = message_identity(message_content(message))
    if key not in history_by_key:
      raise RunCheckpointMismatch(f"checkpoint 中的消息 {key} 尚未写入 Run {run_id}")


class RunEventMismatch(InvalidRunState):
  """Run 的终态与生命周期或审批事件不一致。"""


async def validate_run_event_consistency(
  store: ChatStore,
  *,
  thread_id: str,
  run_id: str,
) -> None:
  """检查终态对应的生命周期事实，以及结束后是否仍有待处理审批。"""
  run = await store.get_run(run_id, thread_id)
  if run is None:
    raise RunNotFound("Run not found")
  if not RunStatus(run["status"]).terminal:
    return
  events = await store.list_run_events(thread_id, run_id)
  lifecycle = next(
    (event for event in reversed(events) if event["category"] == "lifecycle"), None
  )
  if lifecycle is None or lifecycle["content"].get("status") != run["status"]:
    raise RunEventMismatch(f"Run {run_id} 的终态缺少匹配事件")
  approval = next(
    (event for event in reversed(events) if event["category"] == "approval"), None
  )
  if approval is not None and approval["event_type"] == "approval_required":
    raise RunEventMismatch(f"Run {run_id} 结束后仍存在有效审批")
