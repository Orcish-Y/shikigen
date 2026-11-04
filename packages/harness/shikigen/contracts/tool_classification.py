"""工具执行类型与业务标签；标签不参与定位工具或选择执行适配器。"""

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

ToolKind = Literal["native", "http", "python", "mcp"]


def deduplicate_tool_tags(tool_tags: list[str]) -> list[str]:
  return list(dict.fromkeys(tool_tags))


ToolTags = Annotated[
  list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]],
  AfterValidator(deduplicate_tool_tags),
]


class ToolClassification(BaseModel):
  model_config = ConfigDict(extra="forbid", frozen=True)

  kind: ToolKind
  tags: ToolTags = Field(default_factory=list)
