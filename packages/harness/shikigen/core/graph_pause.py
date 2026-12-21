"""从执行日志锁定根 checkpoint，并展开其中的全部待响应 Interrupt。"""

from collections.abc import Mapping
from typing import Any

from langchain_core.messages import AIMessage, ToolCall
from langgraph.types import Interrupt

from shikigen.contracts.agents import AgentUnavailable
from shikigen.contracts.events import DelegatedApproval
from shikigen.core.execution import ExecutionPause


class InvalidCheckpoint(ValueError):
  """已读取的 checkpoint 不满足暂停结构或坐标约束。"""


def _latest_tool_calls(messages) -> list[ToolCall]:
  """与审批中间件一致，只读取最后一条 AI 消息里的调用。"""
  return next(
    (
      message.tool_calls
      for message in reversed(messages)
      if isinstance(message, AIMessage)
    ),
    [],
  )


class GraphPauseCollector:
  def __init__(self, thread_id: str):
    self.thread_id = thread_id
    self.checkpoint: dict | None = None

  def coordinate(self, config: Any) -> dict:
    values = config.get("configurable", {}) if isinstance(config, Mapping) else {}
    if (
      values.get("thread_id") != self.thread_id
      or not isinstance(values.get("checkpoint_ns"), str)
      or not isinstance(values.get("checkpoint_id"), str)
      or not values["checkpoint_id"]
    ):
      raise InvalidCheckpoint("Incomplete or foreign checkpoint coordinate")
    return {
      "configurable": {
        key: values[key] for key in ("thread_id", "checkpoint_ns", "checkpoint_id")
      }
    }

  def observe(self, event: object) -> None:
    if not isinstance(event, Mapping) or event.get("method") != "checkpoints":
      return
    params = event["params"]
    if params["namespace"] == []:
      coordinate = self.coordinate(params["data"]["config"])
      if coordinate["configurable"]["checkpoint_ns"]:
        raise InvalidCheckpoint("Root checkpoint must have an empty namespace")
      self.checkpoint = coordinate

  async def read_pause(self, agent) -> ExecutionPause | None:
    if self.checkpoint is None:
      raise InvalidCheckpoint("Execution did not expose its root checkpoint")
    snapshot = await agent.aget_state(self.checkpoint, subgraphs=True)
    if self.coordinate(snapshot.config) != self.checkpoint:
      raise InvalidCheckpoint("Graph returned a different checkpoint")
    graph = agent.get_graph() if callable(getattr(agent, "get_graph", None)) else None
    graph_nodes = graph.nodes if graph is not None else None
    if graph_nodes is not None and any(
      task.name not in graph_nodes for task in snapshot.tasks
    ):
      raise AgentUnavailable("checkpoint 的待执行节点与最新执行图不兼容")
    pending: dict[str, dict] = {}

    async def collect_interrupts(state) -> set[str]:
      namespace = self.coordinate(state.config)["configurable"]["checkpoint_ns"]
      found: set[str] = set()
      for task in state.tasks:
        nested = task.state
        if nested is not None:
          if isinstance(nested, Mapping):
            raise InvalidCheckpoint("Nested checkpoint was not expanded")
          nested_ids = await collect_interrupts(nested)
          if {item.id for item in task.interrupts} != nested_ids:
            raise InvalidCheckpoint("Nested Interrupts disagree with parent task")
          found.update(nested_ids)
        else:
          for item in task.interrupts:
            if not isinstance(item.id, str) or not item.id or item.id in pending:
              raise InvalidCheckpoint("Missing or duplicate Interrupt identity")
            pending[item.id] = {
              "id": item.id,
              "value": item.value,
              "namespace": namespace,
            }
            value = item.value
            actions = (
              value.get("action_requests", []) if isinstance(value, dict) else []
            )
            if isinstance(actions, list) and actions:
              if (
                task.name.endswith(".after_model")
                and graph_nodes is not None
                and "tools" not in graph_nodes
              ):
                raise AgentUnavailable("审批后需要的工具节点已不可用")
              if not all(isinstance(action, dict) for action in actions):
                raise InvalidCheckpoint("Invalid approval action")
              execution = actions[0].get("execution")
              if any(action.get("execution") != execution for action in actions):
                raise InvalidCheckpoint("Approval spans multiple executions")
              calls = _latest_tool_calls(state.values.get("messages", []))
              if execution is not None:
                child_namespace, calls = await self._read_delegated_calls(
                  agent, state, item, execution, calls
                )
                pending[item.id]["namespace"] = child_namespace
              # 仅核对原调用，当前策略由恢复执行的审批中间件处理。
              calls_by_id = {call["id"]: call for call in calls}
              if len(calls_by_id) != len(calls):
                raise InvalidCheckpoint("Duplicate tool call ID in approval")
              for action in actions:
                call = calls_by_id.pop(action.get("tool_call_id"), None)
                if call is None or any(
                  call[key] != action.get(key) for key in ("name", "args")
                ):
                  raise InvalidCheckpoint("Approval does not match its tool call")
            found.add(item.id)
      return found

    await collect_interrupts(snapshot)
    if pending:
      return ExecutionPause(self.checkpoint, tuple(pending.values()))
    if snapshot.next or snapshot.interrupts:
      raise InvalidCheckpoint("Paused checkpoint has no complete pending Interrupts")
    return None

  async def _read_delegated_calls(
    self, agent, state, interrupt, execution, calls
  ) -> tuple[str, list[ToolCall]]:
    """按持久父调用和精确子坐标核对工具间接子图，不猜测类型或最新状态。"""
    try:
      scope = DelegatedApproval.model_validate(execution)
    except ValueError as error:
      raise InvalidCheckpoint("Invalid delegated approval identity") from error
    parent_coordinate = scope.parent_checkpoint.model_dump(mode="json")
    coordinate = self.coordinate(scope.checkpoint.model_dump(mode="json"))
    if len(scope.path) != 1 or self.coordinate(state.config) != parent_coordinate:
      raise InvalidCheckpoint("Delegation parent checkpoint does not match")
    namespace = coordinate["configurable"]["checkpoint_ns"]
    if not namespace or namespace == parent_coordinate["configurable"]["checkpoint_ns"]:
      raise InvalidCheckpoint("Delegation requires a distinct child checkpoint")
    parent_calls = [call for call in calls if call["id"] == scope.path[-1].tool_call_id]
    if (
      len(parent_calls) != 1
      or parent_calls[0]["name"] != "task"
      or (
        parent_calls[0]["args"].get("agent_type", "general")
        != scope.path[-1].agent_type
      )
    ):
      raise InvalidCheckpoint("Approval does not belong to the original delegation")
    child_checkpoint = await agent.checkpointer.aget_tuple(coordinate)
    if (
      child_checkpoint is None or self.coordinate(child_checkpoint.config) != coordinate
    ):
      raise InvalidCheckpoint("Missing exact child checkpoint")
    parent = parent_coordinate["configurable"]
    if (
      child_checkpoint.metadata.get("parents", {}).get(parent["checkpoint_ns"])
      != parent["checkpoint_id"]
    ):
      raise InvalidCheckpoint("Child checkpoint belongs to another parent")
    child_interrupts = [
      pending
      for _, channel, values in child_checkpoint.pending_writes
      if channel == "__interrupt__"
      for pending in (values if isinstance(values, (list, tuple)) else [])
      if isinstance(pending, Interrupt)
      and pending.id == interrupt.id
      and pending.value == interrupt.value
    ]
    if len(child_interrupts) != 1:
      raise InvalidCheckpoint("Child Interrupt does not match its persisted checkpoint")
    messages = child_checkpoint.checkpoint["channel_values"].get("messages", [])
    return namespace, _latest_tool_calls(messages)
