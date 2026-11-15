"""Agent 工具审批策略、middleware 构建与人工决策校验。"""

from typing import Any, cast

from langchain.agents.middleware import AgentState, HumanInTheLoopMiddleware
from langchain.agents.middleware.human_in_the_loop import InterruptOnConfig

from shikigen.contracts.agents import AgentUnavailable
from shikigen.contracts.events import ApprovalRequired, ApprovalSubmission
from shikigen.contracts.input_schema import get_schema_validator_class
from shikigen.contracts.runs import (
  ApprovalConflict,
  InvalidApprovalResponse,
  InvalidRunState,
)
from shikigen.core.context import AgentRunContext

APPROVAL_POLICY: dict[str, bool | InterruptOnConfig] = {
  "write_file": {"allowed_decisions": ["approve", "reject"]},
  "bash": {"allowed_decisions": ["approve", "reject"]},
}


def validate_tool_bindings(
  required: ApprovalRequired, bindings: dict[str, dict[str, Any]]
) -> None:
  """只核对原动作；禁止凭同名重绑、类型转换或重新生成参数。"""
  call_ids: set[str] = set()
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
      binding = bindings.get(action["name"])
      call_id, args = action.get("tool_call_id"), action.get("args")
      if (
        binding is None
        or action.get("tool_reference") != binding["tool_reference"]
        or not isinstance(call_id, str)
        or not call_id
        or call_id in call_ids
        or not isinstance(action.get("input_schema"), dict)
      ):
        raise AgentUnavailable("待审批工具的身份或选择已变化，无法继续原动作")
      call_ids.add(call_id)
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


class ToolIdentityApprovalMiddleware(
  HumanInTheLoopMiddleware[AgentState, AgentRunContext, Any]
):
  """把执行时的工具身份与动作 ID 一起写入 Interrupt/checkpoint。"""

  def __init__(self, interrupt_on, tool_bindings: dict[str, dict[str, Any]]):
    super().__init__(interrupt_on=interrupt_on)
    self._tool_bindings = tool_bindings

  def _create_action_and_config(self, tool_call, config, state, runtime):
    action, review = super()._create_action_and_config(
      tool_call, config, state, runtime
    )
    cast(dict[str, Any], action).update(
      self._tool_bindings[tool_call["name"]], tool_call_id=tool_call["id"]
    )
    return action, review


def build_approval_middleware(
  tool_names: list[str],
  *,
  tool_bindings: dict[str, dict[str, Any]] | None = None,
) -> HumanInTheLoopMiddleware[AgentState, AgentRunContext, Any]:
  policies = {
    name: policy for name, policy in APPROVAL_POLICY.items() if name in tool_names
  }
  if tool_bindings is not None:
    return ToolIdentityApprovalMiddleware(policies, tool_bindings)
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
