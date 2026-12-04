"""取消时等待不可中断的同步工具退出，避免子执行留下线程副作用。"""

import asyncio
from typing import Any

from langchain.agents.middleware import AgentMiddleware, AgentState, ToolCallRequest
from langchain_core.tools import StructuredTool

from shikigen.utils.invocation import await_invocation_exit


class ToolExitMiddleware(AgentMiddleware[AgentState, Any]):
  async def awrap_tool_call(self, request: ToolCallRequest, handler):
    if isinstance(request.tool, StructuredTool) and request.tool.coroutine is None:
      # 同步执行无法由Task.cancel停止，等待真实调用及回调结束。
      return await await_invocation_exit(asyncio.ensure_future(handler(request)))
    return await handler(request)
