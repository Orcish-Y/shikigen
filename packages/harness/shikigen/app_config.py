import json
import os
import re
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
  BaseModel,
  ConfigDict,
  Field,
  PrivateAttr,
  ValidationError,
  field_validator,
)

from shikigen.contracts.agents import AgentLibraryConfig
from shikigen.contracts.tool_catalog import ToolReference
from shikigen.contracts.tool_definitions import ToolLibraryConfig

DEFAULT_CONFIG_PATH = Path("config.json")
_ENV_VAR_PATTERN = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)")


class AppConfigError(RuntimeError):
  """Raised when the application configuration cannot be loaded or validated."""


class ModelConfig(BaseModel):
  """Validated configuration for the application's chat model."""

  model_config = ConfigDict(extra="forbid")

  default: str = Field(default="deepseek-v4-flash", min_length=1)
  provider: str = Field(default="deepseek", min_length=1)
  base_url: str | None = Field(default=None, min_length=1)


class HttpMcpServerConfig(BaseModel):
  model_config = ConfigDict(extra="forbid")

  transport: Literal["http"]
  url: str = Field(min_length=1)
  headers: dict[str, str] | None = None
  timeout: float | None = Field(default=None, gt=0)
  sse_read_timeout: float | None = Field(default=None, gt=0)
  terminate_on_close: bool | None = None


class StdioMcpServerConfig(BaseModel):
  model_config = ConfigDict(extra="forbid")

  transport: Literal["stdio"]
  command: str = Field(min_length=1)
  args: list[str] = Field(default_factory=list)
  env: dict[str, str] | None = None
  cwd: str | None = None
  encoding: str | None = None
  encoding_error_handler: Literal["strict", "ignore", "replace"] | None = None


McpServerConfig = Annotated[
  HttpMcpServerConfig | StdioMcpServerConfig,
  Field(discriminator="transport"),
]


class McpConfig(BaseModel):
  model_config = ConfigDict(extra="forbid")

  initial_max_attempts: int = Field(default=3, ge=1)
  servers: dict[str, McpServerConfig] = Field(default_factory=dict)


class SubagentConfig(BaseModel):
  """子模型覆盖与稳定工具引用；None继承，[]无工具。"""

  model_config = ConfigDict(extra="forbid")

  model_name: str | None = None
  tools: list[ToolReference] | None = None
  disallowed_tools: list[Annotated[str, Field(min_length=1)]] = Field(
    default_factory=list
  )

  @field_validator("model_name")
  @classmethod
  def validate_model_name(cls, value: str | None) -> str | None:
    if value is not None and not value.strip():
      raise ValueError("子模型名称不能为空白")
    return value


class SubagentsConfig(BaseModel):
  model_config = ConfigDict(extra="forbid")

  general: SubagentConfig = Field(default_factory=SubagentConfig)
  bash: SubagentConfig = Field(
    default_factory=lambda: SubagentConfig(
      tools=[
        ToolReference(catalog="runtime", id=tool_id, name=tool_id)
        for tool_id in ("bash", "read_file", "write_file", "list_dir", "grep")
      ]
    )
  )


class StorageConfig(BaseModel):
  """聊天数据与 checkpoint 的统一存储，相对路径以工作目录为准。"""

  model_config = ConfigDict(extra="forbid")

  path: str = Field(default=".shikigen/data/shikigen.db", min_length=1)
  type: Literal["sqlite"] = "sqlite"


class BackendConfig(BaseModel):
  """桌面宿主每次启动的起始端口和期限；端口占用后递增尝试。"""

  model_config = ConfigDict(extra="forbid", strict=True)

  port: int = Field(default=43127, ge=1, le=65535)
  startup_timeout_seconds: float = Field(default=60, gt=0, allow_inf_nan=False)
  shutdown_timeout_seconds: float = Field(default=10, gt=0, allow_inf_nan=False)


class AppConfig(BaseModel):
  model_config = ConfigDict(extra="forbid")

  _source_path: Path | None = PrivateAttr(default=None)

  @property
  def source_path(self) -> Path | None:
    return self._source_path

  model: ModelConfig
  mcp: McpConfig
  workspace_root: str = Field(default=".", min_length=1)
  subagents: SubagentsConfig = Field(default_factory=SubagentsConfig)
  storage: StorageConfig = Field(default_factory=StorageConfig)
  backend: BackendConfig = Field(default_factory=BackendConfig)
  tool_library: ToolLibraryConfig = Field(default_factory=ToolLibraryConfig)
  agent_library: AgentLibraryConfig | None = None


def _resolve_env_vars(value: object, path: tuple[str | int, ...] = ()) -> object:
  if path in {("tool_library",), ("agent_library",)}:
    return value
  if isinstance(value, dict):
    return {
      key: _resolve_env_vars(item, (*path, str(key))) for key, item in value.items()
    }
  if isinstance(value, list):
    return [_resolve_env_vars(item, (*path, index)) for index, item in enumerate(value)]
  if not isinstance(value, str):
    return value

  match = _ENV_VAR_PATTERN.fullmatch(value)
  if match is None:
    return value

  variable_name = match.group(1)
  if variable_name not in os.environ:
    location = ".".join(str(part) for part in path)
    raise AppConfigError(
      f'Config field "{location}" requires missing environment variable '
      f'"{variable_name}"'
    )
  return os.environ[variable_name]


def load_app_config(
  path: str | Path | None = None, *, defer_library_validation: bool = False
) -> AppConfig:
  """
  Load the application configuration from a file.

  Args:
      path (str | Path | None): The configuration file path. If None, use the
          project-root config file.
        defer_library_validation: Let runtime library readers report invalid agent
          or tool libraries, so valid startup settings can still open history.

  Returns:
      AppConfig: The loaded application configuration.

  Raises:
      AppConfigError: If the file cannot be read or contains an invalid config.
  """
  config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH

  try:
    content = config_path.read_text(encoding="utf-8")
    raw_config = json.loads(content)
    resolved_config = _resolve_env_vars(raw_config)
    try:
      config = AppConfig.model_validate_json(json.dumps(resolved_config))
    except ValidationError as error:
      if not defer_library_validation or not isinstance(resolved_config, dict):
        raise
      unavailable_libraries = {
        failure["loc"][0]
        for failure in error.errors()
        if failure["loc"] and failure["loc"][0] in {"agent_library", "tool_library"}
      }
      if not unavailable_libraries:
        raise
      # 仅启动视图忽略无效库；原文件不变，各库仍从原文件读取并明确报错。
      # todo_11-12-01 这里只是把有问题的过滤掉了，后面要处理这里这么通知到前端，让用户感知到
      config = AppConfig.model_validate_json(
        json.dumps(
          {
            key: value
            for key, value in resolved_config.items()
            if key not in unavailable_libraries
          }
        )
      )
    config._source_path = config_path.resolve()
    return config
  except FileNotFoundError as exc:
    raise AppConfigError(f"Config file not found: {config_path}") from exc
  except json.JSONDecodeError as exc:
    raise AppConfigError(f"Invalid config file: {config_path}\n{exc}") from exc
  except ValidationError as exc:
    details = []
    for error in exc.errors(include_input=False, include_context=False):
      # discriminator 错误的 msg 本身也包含输入，不能直接回显。
      reason = (
        "Invalid transport; expected 'http' or 'stdio'"
        if error["type"] == "union_tag_invalid"
        else error["msg"]
      )
      details.append(f"{'.'.join(map(str, error['loc']))}: {reason}")
    # 原始 ValidationError 及其 traceback 会包含已解析的密钥值。
    raise AppConfigError(
      f"Invalid config file: {config_path}\nvalidation errors:\n" + "\n".join(details)
    ) from None
  except (OSError, UnicodeDecodeError) as exc:
    raise AppConfigError(f"Cannot read config file: {config_path}") from exc
