from typing import Any

from langchain.chat_models import BaseChatModel, init_chat_model

from shikigen.app_config import ModelConfig


def create_chat_model(config: ModelConfig) -> BaseChatModel:
  """Create a LangChain chat model from validated application configuration."""
  model_options = {"base_url": config.base_url} if config.base_url is not None else {}
  if config.provider.lower() == "deepseek":
    # 桌面启动和其他供应商无需加载 DeepSeek SDK。
    from shikigen.core.deepseek_model import DeepSeekChatModel

    return DeepSeekChatModel(model=config.default, **model_options)
  return init_chat_model(
    config.default,
    model_provider=config.provider,
    **model_options,
  )


def resolve_model_input_token_limit(model: BaseChatModel) -> int | None:
  """计算为输出预留空间后的最大输入 token 数，无法确定时返回 None。

  OpenAI 和 DeepSeek 的 max_input_tokens 按总窗口处理。
  独立的输入上限直接参与取最小值，避免重复扣除输出额度。
  """
  profile: dict[str, Any] = dict(model.profile or {})
  max_input_tokens = profile.get("max_input_tokens")
  context_window = profile.get("context_window")
  reserved_output_tokens = getattr(model, "max_tokens", None) or getattr(
    model, "max_output_tokens", None
  )
  if model._llm_type == "openai-chat":
    endpoint = getattr(model, "openai_api_base", None)
    if endpoint and endpoint.rstrip("/") != "https://api.openai.com/v1":
      return None
    context_window = context_window or max_input_tokens
  if model._llm_type == "chat-deepseek":
    if getattr(model, "api_base", "").rstrip("/") not in {
      "https://api.deepseek.com",
      "https://api.deepseek.com/v1",
    }:
      return None
    context_window = context_window or max_input_tokens
    options = {
      **getattr(model, "model_kwargs", {}),
      **(getattr(model, "extra_body", None) or {}),
    }
    effort = options.get("reasoning_effort") or getattr(model, "reasoning_effort", None)
    is_thinking = (options.get("thinking") or {}).get("type") != "disabled"
    # https://api-docs.deepseek.com/api/create-chat-completion/ 的 max_tokens 默认值。
    reserved_output_tokens = (
      reserved_output_tokens
      or options.get("max_tokens")
      or ((131_072 if effort == "max" else 65_536) if is_thinking else 8_192)
    )
  if context_window:
    if reserved_output_tokens is None:
      return None
    available_input_tokens = context_window - reserved_output_tokens
    return (
      min(available_input_tokens, max_input_tokens)
      if max_input_tokens
      else available_input_tokens
    )
  return max_input_tokens
