"""智能体配置、草稿和运行装配契约。"""

from dataclasses import dataclass
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shikigen.contracts.runs import QueryUnavailable, StorageConflict
from shikigen.contracts.tool_catalog import ToolPreview, ToolReference

BUILTIN_AGENT_ID = "builtin-assistant"
LEGACY_SYSTEM_PROMPT = "You are a helpful assistant."


class AgentConfiguration(BaseModel):
  model_config = ConfigDict(extra="forbid", frozen=True)

  id: str = BUILTIN_AGENT_ID
  name: str = "内置助手"
  icon: str | None = "🤖"
  description: str = "沿用现有聊天配置的通用助手。"
  system_prompt: str | None = LEGACY_SYSTEM_PROMPT
  model_name: str | None = None
  tools: list[ToolReference] = Field(default_factory=list)
  delegation_enabled: bool = True
  auto_compaction_enabled: bool = True
  is_enabled: bool = True
  is_builtin: bool = True
  is_deleted: bool = False

  @model_validator(mode="after")
  def validate_builtin(self):
    if self.is_builtin and (self.id != BUILTIN_AGENT_ID or self.is_deleted):
      raise ValueError("The built-in agent has a fixed identity and cannot be deleted")
    if self.id == BUILTIN_AGENT_ID and not self.is_builtin:
      raise ValueError("The built-in identity is reserved")
    return self


class AgentLibraryConfig(BaseModel):
  model_config = ConfigDict(extra="forbid", frozen=True)

  agents: list[AgentConfiguration]
  default_agent_id: str | None

  @model_validator(mode="after")
  def validate_identities(self):
    identities = {agent.id: agent for agent in self.agents}
    if len(identities) != len(self.agents):
      raise ValueError("Duplicate agent identity")
    if BUILTIN_AGENT_ID not in identities:
      raise ValueError("The built-in agent must be retained")
    if self.default_agent_id is not None:
      default_agent = identities.get(self.default_agent_id)
      if (
        default_agent is None
        or default_agent.is_deleted
        or not default_agent.is_enabled
      ):
        raise ValueError("默认智能体必须存在、已启用且未删除，请检查配置")
    return self


class AgentPreview(AgentConfiguration):
  tools: list[ToolPreview] = Field(default_factory=list)
  model_name: str
  model_provider: str
  approval_tools: list[str]


class AgentCatalog(BaseModel):
  data: list[AgentPreview]
  default_agent_id: str | None
  version: str


class AgentConfigurationDraft(BaseModel):
  model_config = ConfigDict(extra="forbid", frozen=True)

  name: str = Field(min_length=1, max_length=120)
  icon: str | None = None
  description: str = ""
  system_prompt: str | None = None
  model_name: str | None = None
  is_enabled: bool = True
  tools: list[ToolReference] = Field(default_factory=list)
  delegation_enabled: bool = False
  auto_compaction_enabled: bool = True

  @field_validator("tools")
  @classmethod
  def require_unique_tools(cls, references: list[ToolReference]):
    identities = {(reference.catalog, reference.id) for reference in references}
    if len(identities) != len(references):
      raise ValueError("不能重复选择同一个工具")
    return references

  @field_validator("name", "model_name")
  @classmethod
  def reject_blank_name(cls, value: str | None) -> str | None:
    if value is not None and not value.strip():
      raise ValueError("名称不能为空白")
    return value


@dataclass(frozen=True, kw_only=True)
class AgentRunConfiguration:
  model_name: str | None
  system_prompt: str | None
  tool_references: tuple[ToolReference, ...]
  delegation_enabled: bool
  auto_compaction_enabled: bool = True

  @classmethod
  def from_configuration(
    cls, configuration: AgentConfiguration | AgentConfigurationDraft
  ) -> Self:
    return cls(
      model_name=configuration.model_name,
      system_prompt=configuration.system_prompt,
      tool_references=tuple(configuration.tools),
      delegation_enabled=configuration.delegation_enabled,
      auto_compaction_enabled=configuration.auto_compaction_enabled,
    )


class AgentWrite(BaseModel):
  model_config = ConfigDict(extra="forbid")
  configuration: AgentConfigurationDraft
  version: str


class AgentCreate(AgentWrite):
  source_agent_id: str | None = None


class AgentDefaultWrite(BaseModel):
  model_config = ConfigDict(extra="forbid")
  agent_id: str
  version: str


class AgentAvailabilityWrite(BaseModel):
  model_config = ConfigDict(extra="forbid")
  is_enabled: bool
  version: str


class AgentDelete(BaseModel):
  model_config = ConfigDict(extra="forbid")
  version: str


class AgentConfigurationRead(BaseModel):
  configuration: AgentConfiguration
  version: str
  global_model_name: str
  default_agent_id: str | None


class AgentDetail(AgentConfigurationRead):
  preview: AgentPreview = Field(serialization_alias="data")


class AgentNotFound(ValueError):
  """所请求的已保存智能体不存在。"""


class AgentUnavailable(StorageConflict):
  """智能体已删除或不可用，不能接受新执行。"""


class AgentDisabled(AgentUnavailable):
  """智能体停用；保留已有待审批运行，重新启用后可重试。"""


class AgentConfigurationUnavailable(QueryUnavailable):
  """配置来源暂不可读或无效；修复文件后可以重试。"""
