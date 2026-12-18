from langchain_core.messages import AIMessage
from langchain_deepseek import ChatDeepSeek


class DeepSeekChatModel(ChatDeepSeek):
  """补回 langchain-deepseek 1.2.1 在工具请求序列化时遗漏的推理字段。"""

  def _get_request_payload(self, input_, *, stop=None, **kwargs):
    payload = super()._get_request_payload(input_, stop=stop, **kwargs)
    if payload.get("tools") and "messages" in payload:
      messages = self._convert_input(input_).to_messages()
      for message, entry in zip(messages, payload["messages"], strict=True):
        if isinstance(message, AIMessage):
          reasoning = message.additional_kwargs.get("reasoning_content")
          if isinstance(reasoning, str):
            entry["reasoning_content"] = reasoning
    return payload
