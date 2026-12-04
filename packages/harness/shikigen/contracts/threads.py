"""会话创建、详情和列表查询的公开契约。"""

from typing import TypedDict

from pydantic import BaseModel, ConfigDict, Field

from shikigen.contracts.runs import RunStatus


class InvalidThreadCursor(ValueError):
  """游标无法解释为本版本的会话排序边界。"""


class ThreadCreate(BaseModel):
  model_config = ConfigDict(extra="forbid")
  agent_id: str | None = Field(default=None, min_length=1)


class ThreadDetail(TypedDict):
  """会话详情及列表项共用的已提交读取结果。"""

  id: str
  user_id: str | None
  title: str | None
  created_at: str
  updated_at: str
  run_id: str | None
  run_status: RunStatus | None
  agent_id: str | None
  agent_name: str | None
  agent_icon: str | None
  agent_is_deleted: bool


class ThreadPage(TypedDict):
  data: list[ThreadDetail]
  next_cursor: str | None
