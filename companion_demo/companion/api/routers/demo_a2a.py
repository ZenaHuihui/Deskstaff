"""Built-in demo A2A research agent endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..common import ApiError, read_json
from ..deps import get_demo_agent
from ..runtime import call

router = APIRouter(tags=["demo-a2a"])


@router.get("/demo-agent/.well-known/agent-card.json")
async def agent_card(request: Request, agent=Depends(get_demo_agent)):
    if agent is None:
        raise ApiError(404, "演示外部智能体未启用", "not_found")
    port = request.url.port or getattr(request.app.state, "port", None) or 8788
    return await call(agent.card, f"http://127.0.0.1:{port}")


@router.post("/demo-a2a")
async def demo_rpc(request: Request, agent=Depends(get_demo_agent)):
    if agent is None:
        raise ApiError(404, "演示外部智能体未启用", "not_found")
    body = await read_json(request)
    return await call(agent.handle_rpc, body)
