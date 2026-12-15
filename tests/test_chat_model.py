import unittest
from unittest.mock import Mock, patch

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_deepseek import ChatDeepSeek
from shikigen.app_config import ModelConfig
from shikigen.core.model import create_chat_model, resolve_model_input_token_limit


class CreateChatModelTests(unittest.TestCase):
  def test_creates_model_from_validated_config(self) -> None:
    config = ModelConfig(
      default="configured-model",
      provider="configured-provider",
      base_url="https://models.example.com/v1",
    )
    configured_model = Mock()

    with patch(
      "shikigen.core.model.init_chat_model",
      return_value=configured_model,
    ) as init_model:
      model = create_chat_model(config)

    self.assertIs(model, configured_model)
    init_model.assert_called_once_with(
      "configured-model",
      model_provider="configured-provider",
      base_url="https://models.example.com/v1",
    )

  def test_omits_missing_base_url(self) -> None:
    config = ModelConfig(default="configured-model", provider="configured-provider")

    with patch("shikigen.core.model.init_chat_model") as init_model:
      create_chat_model(config)

    init_model.assert_called_once_with(
      "configured-model",
      model_provider="configured-provider",
    )


class ModelInputTokenLimitTests(unittest.TestCase):
  def test_model_input_token_limits(self):
    model = ChatDeepSeek(
      model="deepseek-v4-flash", api_key="test", base_url="https://api.deepseek.com/v1"
    )
    for options, reserved_output_tokens in [
      ({}, 65536),
      ({"max_tokens": 3000}, 3000),
      ({"extra_body": {"thinking": {"type": "disabled"}}}, 8192),
      ({"reasoning_effort": "max"}, 131072),
    ]:
      with self.subTest(options=options):
        self.assertEqual(
          resolve_model_input_token_limit(model.model_copy(update=options)),
          1048576 - reserved_output_tokens,
        )
    self.assertIsNone(
      resolve_model_input_token_limit(
        model.model_copy(update={"api_base": "https://example.org"})
      )
    )
    self.assertEqual(
      resolve_model_input_token_limit(
        model.model_copy(
          update={
            "profile": {"context_window": 10000, "max_input_tokens": 7500},
            "max_tokens": 2000,
          }
        )
      ),
      7500,
    )
    self.assertEqual(
      resolve_model_input_token_limit(
        FakeMessagesListChatModel(responses=[], profile={"max_input_tokens": 900})
      ),
      900,
    )


if __name__ == "__main__":
  unittest.main()
