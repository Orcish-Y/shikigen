"""Run 与持久事件的只读一致性校验，不访问 checkpoint 或补写业务事实。"""

from shikigen.contracts.runs import InvalidRunState, RunNotFound, RunStatus
from shikigen.persistence import ChatStore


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
