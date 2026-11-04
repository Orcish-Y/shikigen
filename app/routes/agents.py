"""已保存智能体的列表与只读预览。"""

from fastapi import APIRouter, Request, Response
from shikigen.contracts.agents import AgentCatalog, AgentPreview
from shikigen.runtime import Runtime

from app.routes.queries import query_response_policy

router = APIRouter(prefix="/api/agents", tags=["Agents"])


@router.get("")
async def list_agents(request: Request, response: Response) -> AgentCatalog:
  runtime: Runtime = request.app.state.runtime
  with query_response_policy(response):
    return await runtime.agents.list_agents()


@router.get("/{agent_id}")
async def get_agent(
  agent_id: str, request: Request, response: Response
) -> dict[str, AgentPreview]:
  runtime: Runtime = request.app.state.runtime
  with query_response_policy(response):
    return {"data": await runtime.agents.get_agent(agent_id)}
