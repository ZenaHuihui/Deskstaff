"""Health, status, bootstrap, client contract and the global event stream."""
from __future__ import annotations

import json
import queue
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from companion.chief import IMPLEMENTATION_VERSION, IMPLEMENTATION_VERSION_LABEL
from companion.chief_server import _bootstrap, _client_contract
from companion.personas import PERSONA_SCHEMA

from ..common import read_json
from ..deps import get_chief
from ..runtime import call

router = APIRouter(prefix="/api/chief", tags=["meta"])

SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}


@router.get("/health")
async def health(chief=Depends(get_chief)):
    status = await call(chief.system_status)
    embedder = chief.memory.embedder
    embedding_ready = (embedder.service_ready() if hasattr(embedder, "service_ready")
                       else not status["embedding"].get("is_fallback", True))
    return {
        "ok": True,
        "service": "chief-of-staff-demo",
        "version": IMPLEMENTATION_VERSION,
        "version_label": IMPLEMENTATION_VERSION_LABEL,
        "persona_protocol": PERSONA_SCHEMA,
        "model_provider": status["model"]["provider"],
        "model_adapter": status["model"]["realtime"].get("adapter"),
        "embedding_provider": status["embedding"].get("provider"),
        "embedding_model": status["embedding"].get("model"),
        "embedding_ready": embedding_ready,
        "active_persona": status["persona"]["active_id"],
        "counts": status["counts"],
        "subscribers": chief.hub.subscriber_count(),
    }


@router.get("/bootstrap")
async def bootstrap(chief=Depends(get_chief)):
    return await call(_bootstrap, chief)


@router.get("/system/status")
async def system_status(chief=Depends(get_chief)):
    return await call(chief.system_status)


@router.get("/client-contract")
async def client_contract(request: Request):
    contract = _client_contract()
    host = request.headers.get("host") or f"127.0.0.1:{request.url.port or 8788}"
    contract["base_url"] = f"http://{host}"
    return contract


@router.post("/system/probe")
async def system_probe(request: Request, chief=Depends(get_chief)):
    await read_json(request)
    embedder = chief.memory.embedder
    try:
        vectors = await call(embedder.embed_batch, ["连接检查：幕僚长期记忆检索"])
        return {
            "ok": True,
            "embedding": {
                "ok": True,
                "dimension": len(vectors[0]) if vectors else 0,
                "mode": getattr(embedder, "mode", ""),
                "model": getattr(embedder, "model", ""),
            },
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "embedding": {"ok": False, "error": str(exc)[:400]}}


def _event_stream(chief, stop_event):
    subscriber = chief.hub.subscribe()
    try:
        yield ": connected to chief console\n\n"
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
        chief.hub.unsubscribe(subscriber)


@router.get("/stream")
async def chief_stream(request: Request):
    services = request.app.state.services
    return StreamingResponse(
        _event_stream(services.chief, services.stop_event),
        media_type="text/event-stream; charset=utf-8",
        headers=SSE_HEADERS,
    )
