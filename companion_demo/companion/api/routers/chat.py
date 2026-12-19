"""Chat endpoints: JSON response and private SSE stream."""
from __future__ import annotations

import json
import queue
import threading

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from companion import dashboard

from ..common import read_json

router = APIRouter(prefix="/api/chief", tags=["chat"])

_BROKEN = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


def _parse_chat_options(data: dict) -> tuple[str, dict]:
    message = data.get("message")
    if not isinstance(message, str):
        raise ValueError("message 必须是字符串")
    if "personality" in data and not isinstance(data["personality"], dict):
        raise ValueError("personality 必须是完整的五维对象")
    options = {
        "message": message,
        "session_id": data.get("session_id"),
        "force_channel": data.get("force_channel"),
        "personality": data.get("personality"),
    }
    if "image" in data:
        options["image"] = data["image"]
    if "image_source" in data:
        options["image_source"] = data["image_source"]
    return message, options


@router.post("/chat")
async def chat(request: Request):
    chief = request.app.state.services.chief
    data = await read_json(request)
    message, options = _parse_chat_options(data)
    await run_in_threadpool(dashboard.resolve_chat, chief, data.get("interaction"), options)
    result = await run_in_threadpool(chief.chat, **options)
    if result.get("session_id") == "main" and (result.get("task") or {}).get("state") != "FAILED":
        result.update(await run_in_threadpool(dashboard.record_chat, chief, data.get("interaction"), message))
    return result


def _sse_line(event: str, fields: dict) -> str:
    return f"data: {json.dumps({'event': event, **fields}, ensure_ascii=False)}\n\n"


@router.post("/chat/stream")
async def chat_stream(request: Request):
    chief = request.app.state.services.chief
    data = await read_json(request)
    message, options = _parse_chat_options(data)
    interaction = data.get("interaction")
    events: queue.Queue = queue.Queue()

    def worker():
        started = False

        def emit(event: str, **fields):
            nonlocal started
            started = True
            events.put(("event", event, fields))

        try:
            dashboard.resolve_chat(chief, interaction, options)
            result = chief.chat(**options, on_delta=lambda text: emit("delta", text=text))
            if result.get("session_id") == "main" and (result.get("task") or {}).get("state") != "FAILED":
                result.update(dashboard.record_chat(chief, interaction, message))
            emit("done", **result)
        except _BROKEN:
            events.put(("end", None, None))
        except Exception as exc:  # noqa: BLE001
            if not started:
                events.put(("error_before", exc, None))
            else:
                events.put(("event", "error", {"message": "本轮推理中断"}))
        finally:
            events.put(("end", None, None))

    threading.Thread(target=worker, daemon=True, name="chat-stream").start()

    # Wait for the first signal so pre-stream errors keep their HTTP status codes
    # (400 / 409 / 502) instead of being converted into a 200 SSE stream.
    first = await run_in_threadpool(events.get)
    if first[0] == "error_before":
        raise first[1]

    def generate():
        item = first
        while item[0] != "end":
            _, event, fields = item
            yield _sse_line(event, fields)
            item = events.get()

    return StreamingResponse(
        generate(),
        media_type="text/event-stream; charset=utf-8",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
