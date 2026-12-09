"""草稿测试私有寻址，运行事实和 SSE 沿用聊天契约。"""

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from shikigen.contracts.agent_tests import AgentTestApprovalSubmission, AgentTestSend
from shikigen.contracts.agents import AgentConfigurationUnavailable
from shikigen.contracts.runs import InvalidApprovalResponse, InvalidRunState
from shikigen.runtime.run_observation import RunObservation
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.routes.run import ObservationResponse


class AgentTestCachePolicy:
  """仅修改测试响应的缓存头；正式请求沿原 ASGI 链执行。"""

  def __init__(self, app: ASGIApp):
    self.app = app

  async def __call__(self, scope: Scope, receive: Receive, send: Send):
    if scope["type"] != "http" or not scope["path"].startswith("/api/agent-tests"):
      await self.app(scope, receive, send)
      return

    async def send_private_response(message: Message):
      if message["type"] == "http.response.start":
        MutableHeaders(scope=message)["Cache-Control"] = "no-store"
      await send(message)

    await self.app(scope, receive, send_private_response)


router = APIRouter(prefix="/api/agent-tests", tags=["Agent tests"])


def project_test_run(snapshot):
  return {
    **{key: value for key, value in snapshot.items() if key != "id"},
    "run_id": snapshot["id"],
  }


@router.post("")
async def create_test(request: Request):
  tests = request.app.state.runtime.agent_tests
  session = await tests.accept(tests.create())
  return {"test_session_id": session.test_session_id, "thread_id": session.thread_id}


@router.post("/{test_session_id}/stream")
async def send_test(
  test_session_id: str, body: AgentTestSend, request: Request
) -> StreamingResponse:
  tests = request.app.state.runtime.agent_tests
  execution = await tests.accept(tests.start_run(test_session_id, body))
  return ObservationResponse(RunObservation.from_execution(execution))


@router.post("/{test_session_id}/runs/{run_id}/approval-decisions")
async def submit_test_approval(
  test_session_id: str,
  run_id: str,
  body: AgentTestApprovalSubmission,
  request: Request,
) -> StreamingResponse:
  tests = request.app.state.runtime.agent_tests
  try:
    observation = await tests.resume_run(test_session_id, run_id, body)
  except InvalidApprovalResponse as error:
    raise HTTPException(422, str(error)) from error
  except AgentConfigurationUnavailable as error:
    raise HTTPException(
      503,
      detail={"code": "approval_configuration_unavailable", "message": str(error)},
      headers={"Retry-After": "1"},
    ) from error
  except InvalidRunState as error:
    raise HTTPException(503, str(error), headers={"Retry-After": "1"}) from error
  return ObservationResponse(observation)


@router.post("/{test_session_id}/runs/{run_id}/cancel")
async def cancel_test(test_session_id: str, run_id: str, request: Request):
  tests = request.app.state.runtime.agent_tests

  async def cancel():
    async with tests.borrow(test_session_id) as session:
      return await session.runs.cancel_run(session.thread_id, run_id)

  try:
    run = await tests.accept(cancel())
  except InvalidRunState as error:
    raise HTTPException(503, str(error), headers={"Retry-After": "1"}) from error
  return {"data": project_test_run(run)}


@router.delete("/{test_session_id}", status_code=204)
async def close_test(test_session_id: str, request: Request):
  tests = request.app.state.runtime.agent_tests
  await tests.accept(tests.close(test_session_id))
  return Response(status_code=204)


@router.delete("", status_code=204)
async def close_remaining_tests(request: Request):
  tests = request.app.state.runtime.agent_tests
  await tests.accept(tests.close_remaining())
  return Response(status_code=204)
