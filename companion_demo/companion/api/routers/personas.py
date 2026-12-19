"""Persona catalog, custom persona CRUD, trials and session history."""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from companion.chief_server import _persona_spec_from_body

from ..common import read_json
from ..deps import get_chief
from ..runtime import call

router = APIRouter(prefix="/api/chief", tags=["personas"])

PERSONA_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")


def _check_persona_id(persona_id: str) -> str:
    if not PERSONA_ID_RE.fullmatch(persona_id or ""):
        raise KeyError("接口不存在")
    return persona_id


@router.get("/personas")
async def list_personas(chief=Depends(get_chief)):
    return await call(chief.persona_catalog)


@router.get("/personas/schema")
async def persona_schema(chief=Depends(get_chief)):
    return await call(chief.persona_schema)


@router.get("/personas/trials")
async def list_trials(chief=Depends(get_chief)):
    return {"trials": await call(chief.list_trials)}


@router.post("/personas/active")
async def set_active(request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.set_active_persona, str(data.get("persona_id") or ""))


@router.post("/personas/validate")
async def validate_persona(request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.validate_persona, _persona_spec_from_body(data))


@router.post("/personas")
async def create_persona(request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    saved = await call(chief.save_custom_persona, _persona_spec_from_body(data))
    return JSONResponse(status_code=201, content=saved)


@router.post("/personas/trials")
async def start_trial(request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    created = await call(chief.start_trial, str(data.get("persona_id") or ""))
    return JSONResponse(status_code=201, content=created)


@router.post("/personas/trials/{trial_id}/adopt")
async def adopt_trial(trial_id: str, request: Request, chief=Depends(get_chief)):
    await read_json(request)
    return await call(chief.adopt_trial, trial_id)


@router.post("/personas/trials/{trial_id}/eliminate")
async def eliminate_trial_post(trial_id: str, request: Request, chief=Depends(get_chief)):
    await read_json(request)
    return await call(chief.eliminate_trial, trial_id)


@router.delete("/personas/trials/{trial_id}")
async def eliminate_trial_delete(trial_id: str, chief=Depends(get_chief)):
    return await call(chief.eliminate_trial, trial_id)


@router.post("/personas/trials/{trial_id}")
async def unsupported_trial_action(trial_id: str, request: Request):
    await read_json(request)
    raise ValueError("试聘操作不支持")


@router.get("/personas/{persona_id}")
async def get_persona(persona_id: str, chief=Depends(get_chief)):
    pid = _check_persona_id(persona_id)
    return await call(chief.get_persona_spec, pid)


@router.put("/personas/{persona_id}")
async def update_persona(persona_id: str, request: Request, chief=Depends(get_chief)):
    pid = _check_persona_id(persona_id)
    data = await read_json(request)
    saved = await call(chief.save_custom_persona, _persona_spec_from_body(data), persona_id=pid)
    return saved


@router.patch("/personas/{persona_id}")
async def patch_persona(persona_id: str, request: Request, chief=Depends(get_chief)):
    return await update_persona(persona_id, request, chief)


@router.delete("/personas/{persona_id}")
async def delete_persona(persona_id: str, request: Request, chief=Depends(get_chief)):
    pid = _check_persona_id(persona_id)
    await read_json(request)
    return await call(chief.delete_custom_persona, pid)


@router.get("/sessions/main")
async def main_session(chief=Depends(get_chief)):
    def _read():
        session = chief._ensure_main_session()
        return {"session": session, "messages": chief.list_messages("main", limit=200)}

    return await call(_read)


@router.get("/sessions/{session_id}/messages")
async def session_messages(session_id: str, chief=Depends(get_chief)):
    def _read():
        session = chief._get_session(session_id)
        return {"session": session, "messages": chief.list_messages(session_id, limit=300)}

    return await call(_read)
