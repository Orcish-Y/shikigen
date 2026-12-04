"""已保存智能体的列表、详情与配置保存。"""

from fastapi import APIRouter, Request, Response
from shikigen.contracts.agents import (
  AgentAvailabilityWrite,
  AgentCatalog,
  AgentCreate,
  AgentDefaultWrite,
  AgentDetail,
  AgentWrite,
)
from shikigen.runtime import Runtime
from shikigen.runtime.agent_previews import build_agent_catalog, build_agent_detail

from app.routes.queries import query_response_policy

router = APIRouter(prefix="/api/agents", tags=["Agents"])


@router.put("/default", status_code=204)
async def set_default_agent(body: AgentDefaultWrite, request: Request) -> Response:
  runtime: Runtime = request.app.state.runtime
  await runtime.lifecycle.accept(
    runtime.agent_service.set_default_agent(body.agent_id, body.version)
  )
  return Response(status_code=204)


@router.patch("/{agent_id}", status_code=204)
async def set_agent_enabled(
  agent_id: str, body: AgentAvailabilityWrite, request: Request
) -> Response:
  runtime: Runtime = request.app.state.runtime
  await runtime.lifecycle.accept(
    runtime.agent_service.set_agent_enabled(agent_id, body.is_enabled, body.version)
  )
  return Response(status_code=204)


@router.post("")
async def create_agent(body: AgentCreate, request: Request) -> dict[str, str]:
  runtime: Runtime = request.app.state.runtime
  agent_id = await runtime.lifecycle.accept(runtime.agent_service.create_agent(body))
  return {"agent_id": agent_id}


@router.put("/{agent_id}")
async def save_agent(agent_id: str, body: AgentWrite, request: Request):
  runtime: Runtime = request.app.state.runtime
  return await runtime.lifecycle.accept(
    runtime.agent_service.save_agent(agent_id, body.configuration, body.version)
  )


@router.get("")
async def list_agents(request: Request, response: Response) -> AgentCatalog:
  runtime: Runtime = request.app.state.runtime
  with query_response_policy(response):
    snapshot = await runtime.agent_service.read_agent_library()
    return await build_agent_catalog(
      snapshot, model_config=runtime.config.model, tool_catalog=runtime.tool_catalog
    )


@router.get("/{agent_id}")
async def get_agent(agent_id: str, request: Request, response: Response) -> AgentDetail:
  runtime: Runtime = request.app.state.runtime
  with query_response_policy(response):
    configuration_read = await runtime.agent_service.get_agent_configuration(agent_id)
    return await build_agent_detail(
      configuration_read,
      model_config=runtime.config.model,
      tool_catalog=runtime.tool_catalog,
    )
