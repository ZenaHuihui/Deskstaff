"""A2A agent registry, grants and egress audit chain."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..common import read_json
from ..deps import get_chief
from ..runtime import call

router = APIRouter(prefix="/api/chief", tags=["a2a"])


@router.get("/agents")
async def list_agents(chief=Depends(get_chief)):
    return {"agents": await call(chief.list_agents)}


@router.post("/agents")
async def register_agent(request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    agent = await call(chief.register_agent, str(data.get("card_url") or ""))
    return JSONResponse(status_code=201, content={"agent": agent})


@router.get("/grants")
async def list_grants(chief=Depends(get_chief)):
    return {"grants": await call(chief.list_grants)}


@router.post("/grants/{grant_id}/revoke")
async def revoke_grant(grant_id: str, request: Request, chief=Depends(get_chief)):
    await read_json(request)
    return await call(chief.revoke_grant, grant_id)


@router.get("/audit")
async def audit(chief=Depends(get_chief)):
    def _read():
        return {"audits": chief.list_egress_audits(120), "chain": chief.verify_audit_chain()}

    return await call(_read)
