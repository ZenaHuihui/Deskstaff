"""Proactive behavior detection lab: replay duplex perception timelines and ask the model to detect behaviors."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..common import read_json
from ..deps import get_chief
from ..runtime import call

router = APIRouter(prefix="/api/chief/proactive", tags=["proactive"])


@router.get("/capabilities")
async def capabilities(chief=Depends(get_chief)):
    return await call(chief.proactive_capabilities)


@router.get("/scenarios")
async def scenarios(chief=Depends(get_chief)):
    return await call(chief.proactive_scenarios)


@router.get("/runs")
async def list_runs(request: Request, chief=Depends(get_chief)):
    raw_limit = request.query_params.get("limit") or "30"
    try:
        limit = max(1, min(200, int(raw_limit)))
    except ValueError as exc:
        raise ValueError("limit 参数无效") from exc
    scenario_id = (request.query_params.get("scenario_id") or "").strip() or None
    return await call(chief.list_proactive_runs, limit=limit, scenario_id=scenario_id)


@router.get("/runs/{run_id}")
async def get_run(run_id: str, chief=Depends(get_chief)):
    return {"run": await call(chief.get_proactive_run, run_id)}


@router.post("/evaluate")
async def evaluate(request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.proactive_evaluate, data)


@router.post("/run")
async def run(request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.proactive_run, data)


# ---------------------------------------------------------------- live duplex
@router.get("/live/{session_id}")
async def live_state(session_id: str, chief=Depends(get_chief)):
    return await call(chief.proactive_live_state, session_id)


@router.post("/live/{session_id}/start")
async def live_start(session_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.start_proactive_live, session_id, data)


@router.post("/live/{session_id}/stop")
async def live_stop(session_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.stop_proactive_live, session_id, data)


@router.post("/live/{session_id}/evaluate")
async def live_evaluate(session_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.proactive_live_evaluate, session_id, data)


@router.post("/live/{session_id}/cue")
async def live_cue(session_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.proactive_live_cue, session_id, data)
