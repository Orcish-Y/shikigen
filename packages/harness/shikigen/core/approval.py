"""Agent 工具审批策略、middleware 构建与人工决策校验。"""

from typing import Any, cast

from langchain.agents.middleware import AgentState, HumanInTheLoopMiddleware
from langchain.agents.middleware.human_in_the_loop import InterruptOnConfig
from langgraph.config import get_config

from shikigen.contracts.agents import AgentUnavailable
from shikigen.contracts.events import (
  ApprovalRequired,
  ApprovalSubmission,
  CheckpointConfig,
  DelegatedApproval,
)
from shikigen.contracts.input_schema import get_schema_validator_class
from shikigen.contracts.runs import (
  ApprovalConflict,
  InvalidApprovalResponse,
  InvalidRunState,
)
from shikigen.core.context import AgentRunContext, DelegationOrigin
from shikigen.core.subagent_capabilities import SubagentTools

APPROVAL_POLICY: dict[str, bool | InterruptOnConfig] = {
  "write_file": {"allowed_decisions": ["approve", "reject"]},
  "bash": {"allowed_decisions": ["approve", "reject"]},
}


def validate_tool_bindings(
  required: ApprovalRequired,
  bindings: dict[str, dict[str, Any]],
  subagent_tools: dict[str, SubagentTools] | None = None,
) -> None:
  """只核对原动作；禁止凭同名重绑、类型转换或重新生成参数。"""
  call_ids: set[tuple[tuple[str, ...], str]] = set()
  for pending in required.interrupts:
    value = pending.value
    actions = value.get("action_requests") if isinstance(value, dict) else None
    reviews = value.get("review_configs") if isinstance(value, dict) else None
    if not isinstance(actions, list) or not actions:
      raise AgentUnavailable("待审批动作缺少可核对的工具身份")
    if not isinstance(reviews, list) or len(reviews) != len(actions):
      raise AgentUnavailable("待审批动作结构已变化，无法继续")
    for action, review in zip(actions, reviews, strict=True):
      if not isinstance(action, dict) or not isinstance(action.get("name"), str):
        raise AgentUnavailable("待审批动作缺少可核对的工具身份")
      execution_path: tuple[str, ...] = ()
      executor_bindings = bindings
      if "execution" in action:
        try:
          scope = DelegatedApproval.model_validate(action["execution"])
        except ValueError as error:
          raise AgentUnavailable("子审批执行归属不可验证") from error
        if len(scope.path) != 1:
          raise AgentUnavailable("当前只支持固定类型单层委派")
        capability = (subagent_tools or {}).get(scope.path[-1].agent_type)
        if capability is not None and capability.availability_error is not None:
          raise capability.availability_error
        executor_bindings = capability.tool_bindings if capability is not None else {}
        execution_path = tuple(call.tool_call_id for call in scope.path)
      binding = executor_bindings.get(action["name"])
      call_id, args = action.get("tool_call_id"), action.get("args")
      if (
        binding is None
        or action.get("tool_reference") != binding["tool_reference"]
        or not isinstance(call_id, str)
        or not call_id
        or (execution_path, call_id) in call_ids
        or not isinstance(action.get("input_schema"), dict)
      ):
        raise AgentUnavailable("待审批工具的身份或选择已变化，无法继续原动作")
      call_ids.add((execution_path, call_id))
      policy = APPROVAL_POLICY.get(action["name"])
      allowed = policy.get("allowed_decisions") if isinstance(policy, dict) else None
      if (
        not isinstance(review, dict)
        or review != {"action_name": action["name"], "allowed_decisions": allowed}
        or not allowed
      ):
        raise AgentUnavailable("工具审批规则或动作结构已变化，无法继续原动作")
      schema = binding["input_schema"]
      if not isinstance(args, dict) or not get_schema_validator_class(schema)(
        schema
      ).is_valid(args):
        raise AgentUnavailable("原工具参数不满足最新输入结构，无法继续原动作")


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

  def _create_action_and_config(self, tool_call, config, state, runtime):
    action, review = super()._create_action_and_config(
      tool_call, config, state, runtime
    )
    cast(dict[str, Any], action).update(
      self._tool_bindings[tool_call["name"]], tool_call_id=tool_call["id"]
    )
    if self._delegation is not None:
      scope = DelegatedApproval(
        path=list(self._delegation.path),
        parent_checkpoint=CheckpointConfig.model_validate(
          self._delegation.parent_checkpoint
        ),
        checkpoint=CheckpointConfig.model_validate(read_execution_checkpoint(runtime)),
      )
      cast(dict[str, Any], action)["execution"] = scope.model_dump(mode="json")
      action["description"] = (
        f"子智能体 {scope.path[-1].agent_type} · {action['description']}"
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
  """按 pending 中的动作顺序验证全部响应；目前只支持 approve/reject。"""
  if set(submission.responses) != {item.id for item in required.interrupts}:
    raise ApprovalConflict("Response keys must match all current Interrupt IDs")
  for item in required.interrupts:
    value = item.value
    if not isinstance(value, dict):
      raise InvalidRunState("Pending Interrupt is not an approval request")
    actions = value.get("action_requests")
    configs = value.get("review_configs")
    if not isinstance(actions, list) or not actions or not isinstance(configs, list):
      raise InvalidRunState("Pending approval has no action/review configuration")
    if len(configs) != len(actions):
      raise InvalidRunState("Each pending action requires a review configuration")
    decisions = submission.responses[item.id].decisions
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
      if decision.type not in allowed_decisions:
        raise InvalidApprovalResponse(f"Decision {decision.type} is not allowed")
  return submission.model_dump(mode="json", exclude_none=True)["responses"]
