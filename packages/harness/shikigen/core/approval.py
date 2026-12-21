"""Agent 工具审批策略、middleware 构建与人工决策校验。"""

from typing import Any, cast

from langchain.agents.middleware import AgentState, HumanInTheLoopMiddleware
from langchain.agents.middleware.human_in_the_loop import InterruptOnConfig
from langgraph.config import get_config

from shikigen.contracts.events import (
  ApprovalRequired,
  ApprovalSubmission,
  CheckpointConfig,
  DelegatedApproval,
  DelegationCall,
)
from shikigen.contracts.runs import (
  ApprovalConflict,
  InvalidApprovalResponse,
  InvalidRunState,
)
from shikigen.core.context import AgentRunContext, DelegationOrigin

APPROVAL_POLICY: dict[str, bool | InterruptOnConfig] = {
  "write_file": {"allowed_decisions": ["approve", "reject"]},
  "bash": {"allowed_decisions": ["approve", "reject"]},
}


def read_execution_checkpoint(runtime) -> dict:
  """从SDK当前执行及checkpoint映射取精确图坐标，不解析namespace。"""
  execution = runtime.execution_info
  if execution is None or execution.thread_id is None:
    raise ValueError("Delegated approval requires checkpoint execution identity")
  checkpoint_map = get_config().get("configurable", {}).get("checkpoint_map", {})
  namespaces = [
    namespace
    for namespace, checkpoint_id in checkpoint_map.items()
    if checkpoint_id == execution.checkpoint_id
  ]
  if len(namespaces) != 1:
    raise ValueError("Cannot identify the executing graph checkpoint")
  return {
    "configurable": {
      "thread_id": execution.thread_id,
      "checkpoint_ns": namespaces[0],
      "checkpoint_id": execution.checkpoint_id,
    }
  }


class ToolIdentityApprovalMiddleware(
  HumanInTheLoopMiddleware[AgentState, AgentRunContext, Any]
):
  """把执行时的工具身份与动作 ID 一起写入 Interrupt/checkpoint。"""

  def __init__(
    self,
    interrupt_on,
    tool_bindings: dict[str, dict[str, Any]],
    *,
    delegation: DelegationOrigin | None = None,
  ):
    super().__init__(interrupt_on=interrupt_on)
    self._tool_bindings = tool_bindings
    self._delegation = delegation

  @staticmethod
  def _process_decision(decision, tool_call, config):
    # 官方中间件按位置分配决定。策略变化后，数量相等也可能对应不同的调用。
    if not tool_call.get("id") or decision.get("tool_call_id") != tool_call["id"]:
      raise ValueError("审批决定与当前工具调用不匹配")
    return HumanInTheLoopMiddleware._process_decision(decision, tool_call, config)

  def _create_action_and_config(self, tool_call, config, state, runtime):
    action, review = super()._create_action_and_config(
      tool_call, config, state, runtime
    )
    cast(dict[str, Any], action).update(
      self._tool_bindings[tool_call["name"]], tool_call_id=tool_call["id"]
    )
    if self._delegation is not None:
      scope = DelegatedApproval(
        path=[
          DelegationCall(
            tool_call_id=self._delegation.tool_call_id,
            agent_type=self._delegation.agent_type,
          )
        ],
        parent_checkpoint=CheckpointConfig.model_validate(
          self._delegation.parent_checkpoint
        ),
        checkpoint=CheckpointConfig.model_validate(read_execution_checkpoint(runtime)),
      )
      cast(dict[str, Any], action)["execution"] = scope.model_dump(mode="json")
      action["description"] = (
        f"子智能体 {self._delegation.agent_type} · {action['description']}"
      )
    return action, review


def build_approval_middleware(
  tool_names: list[str],
  *,
  tool_bindings: dict[str, dict[str, Any]] | None = None,
  delegation: DelegationOrigin | None = None,
) -> HumanInTheLoopMiddleware[AgentState, AgentRunContext, Any]:
  policies = {
    name: policy for name, policy in APPROVAL_POLICY.items() if name in tool_names
  }
  if tool_bindings is not None:
    return ToolIdentityApprovalMiddleware(
      policies, tool_bindings, delegation=delegation
    )
  return HumanInTheLoopMiddleware[AgentState, AgentRunContext, Any](
    interrupt_on=policies
  )


def validate_responses(
  required: ApprovalRequired, submission: ApprovalSubmission
) -> dict:
  """校验原审批请求，调用 ID 仅添加到发给 LangGraph 的副本中。"""
  if set(submission.responses) != {item.id for item in required.interrupts}:
    raise ApprovalConflict("Response keys must match all current Interrupt IDs")
  responses = submission.model_dump(mode="json", exclude_none=True)["responses"]
  for pending in required.interrupts:
    value = pending.value
    if not isinstance(value, dict):
      raise InvalidRunState("Pending Interrupt is not an approval request")
    actions = value.get("action_requests")
    configs = value.get("review_configs")
    if not isinstance(actions, list) or not actions or not isinstance(configs, list):
      raise InvalidRunState("Pending approval has no action/review configuration")
    if len(configs) != len(actions):
      raise InvalidRunState("Each pending action requires a review configuration")
    decisions = responses[pending.id]["decisions"]
    if len(decisions) != len(actions):
      raise InvalidApprovalResponse("Each action requires one ordered decision")
    for action, config, decision in zip(actions, configs, decisions, strict=True):
      if not isinstance(action, dict) or not isinstance(action.get("name"), str):
        raise InvalidRunState("Invalid pending action")
      if not isinstance(config, dict) or config.get("action_name") != action["name"]:
        raise InvalidRunState("Pending action has no matching review configuration")
      allowed_decisions = config.get("allowed_decisions")
      if not isinstance(allowed_decisions, list):
        raise InvalidRunState("Pending action has no matching review configuration")
      if decision["type"] not in allowed_decisions:
        raise InvalidApprovalResponse(f"Decision {decision['type']} is not allowed")
      call_id = action.get("tool_call_id")
      if not isinstance(call_id, str) or not call_id:
        raise InvalidRunState("Missing pending tool call ID")
      decision["tool_call_id"] = call_id
  return responses
