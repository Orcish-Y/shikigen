"""编辑器临时测试请求，不包含正式存储和模型连接配置。"""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from shikigen.contracts.agents import AgentConfigurationDraft
from shikigen.contracts.events import ApprovalSubmission
from shikigen.contracts.messages import Identity


class AgentTestSend(BaseModel):
  model_config = ConfigDict(extra="forbid")
  message: str = Field(min_length=1)
  draft: AgentConfigurationDraft

  @field_validator("message")
  @classmethod
  def require_message_text(cls, message: str) -> str:
    if not message.strip():
      raise ValueError("消息不能为空白")
    return message


class AgentTestApprovalSubmission(ApprovalSubmission):
  checkpoint_id: Identity


class AgentTestUnavailable(ValueError):
  """测试不存在或已结束，不能借其他测试继续。"""
