"""内置工具与工具库工具共用的稳定引用和目录展示契约。"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from shikigen.contracts.tool_classification import ToolKind, ToolTags


class ToolReference(BaseModel):
  model_config = ConfigDict(extra="forbid", frozen=True)

  catalog: Literal["runtime", "tool_library"]
  id: str = Field(min_length=1)
  name: str = Field(min_length=1)

  @model_validator(mode="before")
  @classmethod
  def convert_legacy_source(cls, reference):
    if (
      isinstance(reference, dict)
      and "catalog" not in reference
      and reference.get("source") in ("builtin", "configured_mcp")
    ):
      return {
        **{key: value for key, value in reference.items() if key != "source"},
        "catalog": "runtime",
      }
    return reference


class ToolPreview(ToolReference):
  display_name: str | None = None
  description: str = ""
  kind: ToolKind | None = None
  tags: ToolTags = Field(default_factory=list)
  unavailable_reason: str | None = None
  connection_id: str | None = None
  remote_name: str | None = None


class ToolCatalogRead(BaseModel):
  data: list[ToolPreview]
  unavailable_reason: str | None = None
