"""编辑器临时测试请求，不包含正式存储和模型连接配置。"""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shikigen.contracts.agents import AgentConfigurationDraft


class AgentTestSend(BaseModel):
  model_config = ConfigDict(extra="forbid")
  message: str = Field(min_length=1)
  draft: AgentConfigurationDraft

  @model_validator(mode="after")
  def require_supported_draft(self):
    if not self.message.strip():
      raise ValueError("消息不能为空白")
    if self.draft.tools or self.draft.delegation_enabled:
      raise ValueError("当前草稿测试仅支持无工具且关闭委派的配置")
    return self


class AgentTestUnavailable(ValueError):
  """测试不存在或已结束，不能借其他测试继续。"""
