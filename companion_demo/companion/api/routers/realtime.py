"""Generic full-duplex session manager endpoints (REST + per-session SSE)."""
from __future__ import annotations

import json
import queue
import time

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ..common import read_json
from ..deps import get_chief
from ..runtime import call

router = APIRouter(prefix="/api/chief/realtime", tags=["realtime"])

SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}


@router.get("/capabilities")
async def capabilities(chief=Depends(get_chief)):
    return await call(chief.realtime_capabilities)


@router.get("/sessions")
async def list_sessions(chief=Depends(get_chief)):
    def _read():
        return {"sessions": chief.list_realtime_sessions(40), "capabilities": chief.realtime_capabilities()}

    return await call(_read)


@router.post("/sessions")
async def create_session(request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    def _create():
        return {"session": chief.create_realtime_session(data), "capabilities": chief.realtime_capabilities()}

    return JSONResponse(status_code=201, content=await call(_create))


@router.get("/sessions/{session_id}")
async def get_session(session_id: str, chief=Depends(get_chief)):
    return {"session": await call(chief.get_realtime_session, session_id)}


@router.patch("/sessions/{session_id}/inputs")
async def patch_inputs(session_id: str, request: Request, chief=Depends(get_chief)):
    return await _update_inputs(session_id, request, chief)


@router.post("/sessions/{session_id}/inputs")
async def post_inputs(session_id: str, request: Request, chief=Depends(get_chief)):
    return await _update_inputs(session_id, request, chief)


async def _update_inputs(session_id: str, request: Request, chief):
    data = await read_json(request)
    return {"session": await call(chief.update_realtime_inputs, session_id, data)}


@router.post("/sessions/{session_id}/input/audio")
async def append_audio(session_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.append_realtime_audio, session_id, data)


@router.post("/sessions/{session_id}/input/video")
async def append_video(session_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.append_realtime_video, session_id, data)


@router.post("/sessions/{session_id}/input/append")
async def append_input(session_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return await call(chief.append_realtime_input, session_id, data)


@router.get("/sessions/{session_id}/events")
async def session_events(session_id: str, request: Request, chief=Depends(get_chief)):
    raw_after = request.query_params.get("after") or "0"
    raw_limit = request.query_params.get("limit") or "200"
    try:
        after = max(0, int(raw_after))
        limit = max(1, min(1000, int(raw_limit)))
    except ValueError as exc:
        raise ValueError("after/limit 参数无效") from exc
    return await call(chief.realtime_session_events, session_id, after=after, limit=limit)


def _duplex_stream(live, after: int, stop_event):
    subscriber = live.subscribe()
    last_seq = max(0, int(after))
    try:
        yield ": connected to duplex session\n\n"
        backlog, _latest = live.events_after(after=last_seq, limit=500)
        for event in backlog:
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            yield f"id: {event['seq']}\ndata: {payload}\n\n"
            last_seq = max(last_seq, int(event["seq"]))
        last_ping = time.monotonic()
        while not stop_event.is_set() and not (live.finalized and last_seq >= live.next_seq):
            try:
                event = subscriber.get(timeout=1.0)
            except queue.Empty:
                if live.finalized and last_seq >= live.next_seq:
                    break
                if time.monotonic() - last_ping >= 10:
                    last_ping = time.monotonic()
                    yield ": ping\n\n"
                continue
            seq = int(event.get("seq", 0))
            if seq <= last_seq:
                continue
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            yield f"id: {seq}\ndata: {payload}\n\n"
            last_seq = seq
            last_ping = time.monotonic()
            if event.get("type") == "closed" and last_seq >= live.next_seq:
                break
    finally:
        live.unsubscribe(subscriber)


@router.get("/sessions/{session_id}/stream")
async def session_stream(session_id: str, request: Request, chief=Depends(get_chief)):
    raw_after = request.query_params.get("after") or request.headers.get("last-event-id") or "0"
    try:
        after = max(0, int(raw_after))
    except (ValueError, TypeError):
        after = 0
    await call(chief.get_realtime_session, session_id)
    live = chief._get_live_realtime(session_id)
    if live is None:
        raise ValueError("该实时会话已结束，无法订阅实时事件（可通过 /events 查看有限历史）")
    stop_event = request.app.state.services.stop_event
    return StreamingResponse(_duplex_stream(live, after, stop_event),
                             media_type="text/event-stream; charset=utf-8", headers=SSE_HEADERS)


@router.post("/sessions/{session_id}/close")
async def close_session(session_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    reason = str(data.get("reason") or "user_stop")
    return {"session": await call(chief.close_realtime_session, session_id, reason)}
