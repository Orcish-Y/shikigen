from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, nullcontext

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from shikigen.contracts.agent_tests import AgentTestUnavailable
from shikigen.contracts.agents import AgentConfigurationUnavailable, AgentNotFound
from shikigen.contracts.runs import QueryUnavailable, RunNotFound, StorageConflict
from shikigen.runtime import Runtime, open_runtime

from app.routes import agent_tests, agents, run, thread, tools, workspace
from app.routes.queries import apply_query_response_headers


def create_app(*, runtime: Runtime | None = None) -> FastAPI:
  """创建 HTTP 应用；传入的 runtime 由调用方持有并负责关闭。

  不传 runtime 时，由应用 lifespan 通过 open_runtime 装配和释放资源。
  外部 runtime 必须在整个 HTTP lifespan 期间保持可用。
  """

  @asynccontextmanager
  async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    context = open_runtime() if runtime is None else nullcontext(runtime)
    async with context as active_runtime:
      if runtime is not None:
        await active_runtime.prepare_startup()
      app.state.runtime = active_runtime
      try:
        yield
      finally:
        del app.state.runtime

  app = FastAPI(
    title="Shikigen Agent API",
    version="0.2.0",
    lifespan=lifespan,
  )

  @app.exception_handler(RequestValidationError)
  async def validation_error(request: Request, error: RequestValidationError):
    response = await request_validation_exception_handler(request, error)
    if request.method == "GET" and (
      request.url.path == "/api/threads"
      or request.url.path.startswith("/api/workspace")
    ):
      apply_query_response_headers(response)
    return response

  @app.exception_handler(AgentConfigurationUnavailable)
  async def agent_configuration_unavailable(
    request: Request, error: AgentConfigurationUnavailable
  ):
    return JSONResponse(
      {"detail": str(error)},
      status_code=503,
      headers={"Retry-After": "1", "Cache-Control": "no-store"},
    )

  @app.exception_handler(AgentNotFound)
  async def agent_not_found(request: Request, error: AgentNotFound):
    return JSONResponse(
      {"detail": str(error)}, status_code=404, headers={"Cache-Control": "no-store"}
    )

  @app.exception_handler(StorageConflict)
  async def storage_conflict(request: Request, error: StorageConflict):
    return JSONResponse(
      {"detail": str(error)}, status_code=409, headers={"Cache-Control": "no-store"}
    )

  app.add_middleware(agent_tests.AgentTestCachePolicy)

  @app.exception_handler(AgentTestUnavailable)
  async def test_unavailable(request: Request, error: AgentTestUnavailable):
    return JSONResponse(
      {"detail": str(error)}, status_code=410, headers={"Cache-Control": "no-store"}
    )

  @app.exception_handler(RunNotFound)
  async def run_not_found(request: Request, error: RunNotFound):
    return JSONResponse(
      {"detail": str(error)}, status_code=404, headers={"Cache-Control": "no-store"}
    )

  @app.exception_handler(QueryUnavailable)
  async def query_unavailable(request: Request, error: QueryUnavailable):
    return JSONResponse(
      {"detail": str(error)}, status_code=503, headers={"Cache-Control": "no-store"}
    )

  app.include_router(agent_tests.router)
  app.include_router(thread.router)
  app.include_router(agents.router)
  app.include_router(run.router)
  app.include_router(workspace.router)
  app.include_router(tools.router)
  return app


app = create_app()
