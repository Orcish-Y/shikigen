"""从执行日志锁定根 checkpoint，并展开其中的全部待响应 Interrupt。"""

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import AIMessage
from langgraph.types import Interrupt

from shikigen.contracts.agents import AgentUnavailable
from shikigen.contracts.events import DelegatedApproval
from shikigen.core.execution import ExecutionPause


class InvalidCheckpoint(ValueError):
  """已读取的 checkpoint 不满足暂停结构或坐标约束。"""


def graph_signature(agent) -> str | None:
  """保存节点与连线的结构摘要，不保留 Graph 或智能体配置。"""
  if not callable(getattr(agent, "get_graph", None)):
    return None
  graph = agent.get_graph()
  structure = {
    "nodes": sorted(graph.nodes),
    "edges": sorted(
      (edge.source, edge.target, edge.conditional) for edge in graph.edges
    ),
  }
  return hashlib.sha256(json.dumps(structure, sort_keys=True).encode()).hexdigest()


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
    graph_nodes = (
      agent.get_graph().nodes if callable(getattr(agent, "get_graph", None)) else None
    )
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
            calls = {
              call["id"]: call
              for message in state.values.get("messages", [])
              if isinstance(message, AIMessage)
              for call in message.tool_calls
            }
            for action in actions if isinstance(actions, list) else []:
              if not isinstance(action, dict) or "tool_reference" not in action:
                continue
              if "execution" in action:
                child_namespace = await self._validate_delegated_action(
                  agent, state, item, action
                )
                pending[item.id]["namespace"] = child_namespace
                continue
              call = calls.get(action.get("tool_call_id"))
              if call is None or any(
                call[key] != action.get(key) for key in ("name", "args")
              ):
                raise InvalidCheckpoint("Approval action does not match its tool call")
            found.add(item.id)
      return found

    await collect_interrupts(snapshot)
    if pending:
      return ExecutionPause(
        self.checkpoint, tuple(pending.values()), graph_signature(agent)
      )
    if snapshot.next or snapshot.interrupts:
      raise InvalidCheckpoint("Paused checkpoint has no complete pending Interrupts")
    return None

  async def _validate_delegated_action(self, agent, state, interrupt, action) -> str:
    """按持久父调用和精确子坐标核对工具间接子图，不猜测类型或最新状态。"""
    try:
      scope = DelegatedApproval.model_validate(action["execution"])
    except ValueError as error:
      raise InvalidCheckpoint("Invalid delegated approval identity") from error
    parent_coordinate = scope.parent_checkpoint.model_dump(mode="json")
    coordinate = self.coordinate(scope.checkpoint.model_dump(mode="json"))
    if len(scope.path) != 1 or self.coordinate(state.config) != parent_coordinate:
      raise InvalidCheckpoint("Delegation parent checkpoint does not match")
    namespace = coordinate["configurable"]["checkpoint_ns"]
    if not namespace or namespace == parent_coordinate["configurable"]["checkpoint_ns"]:
      raise InvalidCheckpoint("Delegation requires a distinct child checkpoint")
    parent_message = next(
      (
        message
        for message in reversed(state.values.get("messages", []))
        if isinstance(message, AIMessage)
      ),
      None,
    )
    parent_calls = (
      [
        call
        for call in parent_message.tool_calls
        if call["id"] == scope.path[-1].tool_call_id
      ]
      if parent_message is not None
      else []
    )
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
    calls = [
      call
      for message in child_checkpoint.checkpoint["channel_values"].get("messages", [])
      if isinstance(message, AIMessage)
      for call in message.tool_calls
      if call["id"] == action.get("tool_call_id")
    ]
    if len(calls) != 1 or any(
      calls[0][key] != action.get(key) for key in ("name", "args")
    ):
      raise InvalidCheckpoint("Child approval does not match its original tool call")
    return namespace
