"""等待不可中断的本地调用；取消延迟至实际工作退出，清理错误优先传播。"""

import asyncio


async def await_invocation_exit[T](invocation: asyncio.Future[T]) -> T:
  try:
    return await asyncio.shield(invocation)
  except asyncio.CancelledError:
    while not invocation.done():
      try:
        await asyncio.shield(invocation)
      except asyncio.CancelledError:
        continue
    invocation.result()
    raise
