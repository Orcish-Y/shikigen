"""从执行日志锁定根 checkpoint，并展开其中的全部待响应 Interrupt。"""

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import AIMessage

from shikigen.contracts.agents import AgentUnavailable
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
      # todo. 当前只有主agent支持中断？？？后续看看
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

    def collect(state) -> set[str]:
      namespace = self.coordinate(state.config)["configurable"]["checkpoint_ns"]
      found: set[str] = set()
      for task in state.tasks:
        nested = task.state
        if nested is not None:
          if isinstance(nested, Mapping):
            raise InvalidCheckpoint("Nested checkpoint was not expanded")
          nested_ids = collect(nested)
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
              call = calls.get(action.get("tool_call_id"))
              if call is None or any(
                call[key] != action.get(key) for key in ("name", "args")
              ):
                raise InvalidCheckpoint("Approval action does not match its tool call")
            found.add(item.id)
      return found

    collect(snapshot)
    if pending:
      return ExecutionPause(
        self.checkpoint, tuple(pending.values()), graph_signature(agent)
      )
    if snapshot.next or snapshot.interrupts:
      raise InvalidCheckpoint("Paused checkpoint has no complete pending Interrupts")
    return None
