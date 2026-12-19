"""Workbench data API: thin transport adapter over companion.dashboard.handle."""
from __future__ import annotations

from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Request

from companion import dashboard

from ..common import read_json
from ..deps import get_chief
from ..runtime import call

router = APIRouter(prefix="/api/chief/dashboard", tags=["dashboard"])


async def _dispatch(rest: str, request: Request, chief):
    method = request.method
    body = await read_json(request) if method in ("POST", "PATCH") else {}
    query = parse_qs(request.url.query)
    path = "/" + rest.lstrip("/")
    return await call(dashboard.handle, chief, method, path, query, body)


@router.api_route("", methods=["GET", "POST", "PATCH", "DELETE"], include_in_schema=False)
async def dashboard_root(request: Request, chief=Depends(get_chief)):
    return await _dispatch("", request, chief)


@router.get("/{rest:path}", operation_id="dashboard_get")
async def dashboard_get(rest: str, request: Request, chief=Depends(get_chief)):
    return await _dispatch(rest, request, chief)


@router.post("/{rest:path}", operation_id="dashboard_post")
async def dashboard_post(rest: str, request: Request, chief=Depends(get_chief)):
    return await _dispatch(rest, request, chief)


@router.patch("/{rest:path}", operation_id="dashboard_patch")
async def dashboard_patch(rest: str, request: Request, chief=Depends(get_chief)):
    return await _dispatch(rest, request, chief)


@router.delete("/{rest:path}", operation_id="dashboard_delete")
async def dashboard_delete(rest: str, request: Request, chief=Depends(get_chief)):
    return await _dispatch(rest, request, chief)
