"""Legacy companion console API and static pages (kept for / and /chief)."""
from __future__ import annotations

import json
import mimetypes
import queue
import time
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from companion.config import PROJECT_ROOT
from companion.protocol import make_chunks, parse_protocol_chunks

from ..common import ApiError, read_json
from ..deps import get_legacy
from ..runtime import call

router = APIRouter(tags=["legacy"])

WEB_DIR = PROJECT_ROOT / "web"
SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}


def _legacy_stream(service, stop_event):
    subscriber = service.hub.subscribe()
    try:
        yield ": connected to companion lab\n\n"
        last_ping = time.monotonic()
        while not stop_event.is_set():
            try:
                event = subscriber.get(timeout=1.0)
            except queue.Empty:
                if time.monotonic() - last_ping >= 10:
                    last_ping = time.monotonic()
                    yield ": ping\n\n"
                continue
            if not isinstance(event, dict):
                continue
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            yield f"id: {event.get('seq', 0)}\ndata: {payload}\n\n"
            last_ping = time.monotonic()
    finally:
        service.hub.unsubscribe(subscriber)


@router.get("/api/stream")
async def legacy_stream(request: Request):
    services = request.app.state.services
    return StreamingResponse(_legacy_stream(services.legacy, services.stop_event),
                             media_type="text/event-stream; charset=utf-8", headers=SSE_HEADERS)


@router.get("/api/health")
async def legacy_health(service=Depends(get_legacy)):
    memory_status = await call(service.get_memory_status)
    return {
        "ok": True,
        "service": "companion-demo",
        "version": "1.1.0",
        "session_id": service.session_id,
        "provider": service.config["model"].get("provider"),
        "is_mock": service.config["model"].get("provider") == "mock",
        "generating": service.is_generating(),
        "subscribers": service.hub.subscriber_count,
        "memory_ready": bool(memory_status.get("ready")),
        "embedding_provider": memory_status["embedding"]["provider"],
        "embedding_model": memory_status["embedding"]["model"],
        "extraction_provider": memory_status["extraction"]["provider"],
    }


@router.get("/api/bootstrap")
async def legacy_bootstrap(service=Depends(get_legacy)):
    return await call(service.get_bootstrap)


@router.get("/api/working")
async def legacy_working(service=Depends(get_legacy)):
    return {"working_memory": await call(service.store.get_working, service.session_id)}


@router.get("/api/memory/status")
async def legacy_memory_status(service=Depends(get_legacy)):
    return await call(service.get_memory_status)


@router.get("/api/memories")
async def legacy_memories(request: Request, service=Depends(get_legacy)):
    type_ = request.query_params.get("type")
    if type_ in {"", "all", "none"}:
        type_ = None
    if type_ is not None and type_ not in {"semantic", "episodic", "procedural"}:
        raise ApiError(400, "type 参数无效")
    q = request.query_params.get("q") or ""
    raw_limit = request.query_params.get("limit") or "200"
    try:
        limit = max(1, min(500, int(raw_limit)))
    except ValueError as exc:
        raise ApiError(400, "limit 参数无效") from exc
    items = await call(service.store.get_memories, type_=type_, q=q, limit=limit)
    return {"memories": items, "query": q, "type": type_}


@router.get("/api/memory/ops")
async def legacy_memory_ops(request: Request, service=Depends(get_legacy)):
    raw_limit = request.query_params.get("limit") or "30"
    try:
        limit = max(1, min(200, int(raw_limit)))
    except ValueError as exc:
        raise ApiError(400, "limit 参数无效") from exc
    return {"operations": await call(service.store.list_memory_ops, limit)}


@router.get("/api/traces")
async def legacy_traces(request: Request, service=Depends(get_legacy)):
    kind = request.query_params.get("kind")
    if kind in {"", "all"}:
        kind = None
    raw_limit = request.query_params.get("limit") or "60"
    try:
        limit = max(1, min(200, int(raw_limit)))
    except ValueError as exc:
        raise ApiError(400, "limit 参数无效") from exc
    return {"traces": await call(service.store.list_traces, limit=limit, kind=kind)}


@router.get("/api/traces/{trace_id}")
async def legacy_trace(trace_id: str, service=Depends(get_legacy)):
    trace = await call(service.store.get_trace, trace_id)
    if not trace:
        raise ApiError(404, "调用轨迹不存在", "not_found")
    return {"trace": trace}


@router.get("/api/feed")
async def legacy_feed(request: Request, service=Depends(get_legacy)):
    raw_after = request.query_params.get("after") or "0"
    raw_limit = request.query_params.get("limit") or "200"
    try:
        after = max(0, int(raw_after))
        limit = max(1, min(500, int(raw_limit)))
    except ValueError as exc:
        raise ApiError(400, "after/limit 参数无效") from exc
    events = await call(service.store.get_feed, after=after, limit=limit)
    latest = await call(service.store.last_feed_seq)
    return {"events": events, "latest_seq": latest}


@router.get("/api/session")
async def legacy_session(service=Depends(get_legacy)):
    return {"session": await call(service.store.get_session, service.session_id)}


@router.post("/api/perception")
async def legacy_perception(request: Request, service=Depends(get_legacy)):
    data = await read_json(request)
    return await call(service.observe_event, data)


@router.post("/api/chat")
async def legacy_chat(request: Request, service=Depends(get_legacy)):
    data = await read_json(request)
    if not isinstance(data.get("message"), str):
        raise ApiError(400, "message 必须是字符串")
    return await call(service.chat, data["message"])


@router.post("/api/interrupt")
async def legacy_interrupt(request: Request, service=Depends(get_legacy)):
    await read_json(request)
    return await call(service.interrupt)


@router.post("/api/memory/consolidate")
async def legacy_consolidate(request: Request, service=Depends(get_legacy)):
    await read_json(request)
    return await call(service.consolidate)


@router.post("/api/memory/search")
async def legacy_memory_search(request: Request, service=Depends(get_legacy)):
    data = await read_json(request)
    query = data.get("query")
    if not isinstance(query, str):
        raise ApiError(400, "query 必须是字符串")
    type_ = data.get("type")
    if type_ is not None and not isinstance(type_, str):
        raise ApiError(400, "type 必须是字符串")
    for flag in ("include_context", "record_access"):
        if flag in data and not isinstance(data[flag], bool):
            raise ApiError(400, f"{flag} 必须是布尔值")
    return await call(
        service.search_memory, query, top_k=data.get("top_k"), type_=type_,
        include_context=data.get("include_context", True),
        record_access=data.get("record_access", True),
    )


@router.post("/api/memory/reindex")
async def legacy_reindex(request: Request, service=Depends(get_legacy)):
    data = await read_json(request)
    reason = data.get("reason")
    if reason is not None and not isinstance(reason, str):
        raise ApiError(400, "reason 必须是字符串")
    result = await call(service.rebuild_memory_index, (reason or "在开发控制台手动重建向量索引")[:200])
    return {"result": result, "status": await call(service.get_memory_status)}


@router.post("/api/memories")
async def legacy_create_memory(request: Request, service=Depends(get_legacy)):
    data = await read_json(request)
    memory = await call(service.create_memory, data)
    return JSONResponse(status_code=201, content={"memory": memory})


@router.post("/api/session/new")
async def legacy_new_session(request: Request, service=Depends(get_legacy)):
    data = await read_json(request)
    return await call(service.new_session, str(data.get("title") or "新会话"))


@router.post("/api/working/clear")
async def legacy_clear_working(request: Request, service=Depends(get_legacy)):
    await read_json(request)
    return {"working_memory": await call(service.clear_working)}


@router.post("/api/reset")
async def legacy_reset(request: Request, service=Depends(get_legacy)):
    await read_json(request)
    return await call(service.reset_demo)


@router.post("/api/protocol/parse")
async def legacy_protocol_parse(request: Request):
    data = await read_json(request)
    raw = data.get("raw")
    if not isinstance(raw, str):
        raise ApiError(400, "raw 必须是字符串")
    if len(raw) > 20000:
        raise ApiError(413, "raw 超过 20000 字符上限", "payload_too_large")
    chunks = data.get("chunks")
    if chunks is not None:
        if not isinstance(chunks, list) or not all(isinstance(c, str) for c in chunks):
            raise ApiError(400, "chunks 必须是字符串数组")
        if len(chunks) > 500:
            raise ApiError(400, "chunks 最多 500 个分片")
        if "".join(chunks) != raw:
            raise ApiError(400, "chunks 拼接后必须与 raw 完全一致")
        return parse_protocol_chunks(chunks)
    return parse_protocol_chunks(make_chunks(raw))


@router.post("/api/settings")
async def legacy_settings(request: Request, service=Depends(get_legacy)):
    data = await read_json(request)
    settings = await call(service.update_settings, data)
    return {"settings": settings}


@router.put("/api/memories/{memory_id}")
async def legacy_update_memory(memory_id: str, request: Request, service=Depends(get_legacy)):
    if not memory_id.isdigit():
        raise ApiError(404, "接口不存在", "not_found")
    data = await read_json(request)
    memory = await call(service.update_memory, int(memory_id), data)
    return {"memory": memory}


@router.delete("/api/memories/{memory_id}")
async def legacy_delete_memory(memory_id: str, service=Depends(get_legacy)):
    if not memory_id.isdigit():
        raise ApiError(404, "接口不存在", "not_found")
    removed = await call(service.delete_memory, int(memory_id))
    return {"removed": removed}


# ------------------------------------------------------------------ static
def _static_file(path: Path) -> FileResponse:
    try:
        resolved = path.resolve()
        resolved.relative_to(WEB_DIR.resolve())
        if not resolved.is_file():
            raise ValueError("missing")
    except (OSError, ValueError) as exc:
        raise ApiError(404, "资源不存在", "not_found") from exc
    mime = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
    if resolved.suffix == ".js":
        mime = "text/javascript"
    if resolved.suffix in {".html", ".css", ".js"}:
        mime += "; charset=utf-8"
    return FileResponse(resolved, media_type=mime,
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204, headers={"Content-Type": "image/x-icon", "Cache-Control": "no-store"})


@router.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/index.html", methods=["GET", "HEAD"], include_in_schema=False)
async def legacy_index():
    return _static_file(WEB_DIR / "index.html")


@router.api_route("/chief", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/chief/", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/chief.html", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/chief/debug", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/chief/debug/", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/chief/proactive", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/chief/proactive/", methods=["GET", "HEAD"], include_in_schema=False)
@router.api_route("/chief-debug.html", methods=["GET", "HEAD"], include_in_schema=False)
async def chief_console():
    return _static_file(WEB_DIR / "chief.html")


@router.api_route("/assets/{name}", methods=["GET", "HEAD"], include_in_schema=False)
async def chief_asset(name: str):
    if not name or "/" in name or "\\" in name or ".." in name:
        raise ApiError(404, "资源不存在", "not_found")
    return _static_file(WEB_DIR / name)
