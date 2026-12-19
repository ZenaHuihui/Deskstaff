"""Long-term memory endpoints (list, status, search, offline consolidation)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..common import read_json
from ..deps import get_chief
from ..runtime import call

router = APIRouter(prefix="/api/chief", tags=["memory"])


@router.get("/memories")
async def list_memories(request: Request, chief=Depends(get_chief)):
    type_ = request.query_params.get("type")
    if type_ in {"", "all", "none"}:
        type_ = None
    if type_ is not None and type_ not in {"semantic", "episodic", "procedural"}:
        raise ValueError("type 参数无效")
    q = request.query_params.get("q") or ""
    raw_limit = request.query_params.get("limit") or "80"
    try:
        limit = max(1, min(300, int(raw_limit)))
    except ValueError as exc:
        raise ValueError("limit 参数无效") from exc
    return await call(chief.list_memories, type_=type_, q=q, limit=limit)


@router.get("/memory/status")
async def memory_status(chief=Depends(get_chief)):
    return await call(chief.memory_status)


@router.post("/memory/search")
async def search_memory(request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    query_text = data.get("query")
    if not isinstance(query_text, str):
        raise ValueError("query 必须是字符串")
    return await call(chief.search_memory, query_text, top_k=data.get("top_k"), type_=data.get("type"))


@router.post("/memory/consolidate")
async def consolidate_memory(request: Request, chief=Depends(get_chief)):
    await read_json(request)
    return await call(chief.consolidate_memory)
