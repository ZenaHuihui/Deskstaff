"""Shared helpers for the FastAPI access layer."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse

MAX_BODY_BYTES = 2 * 1024 * 1024
TAURI_ORIGINS = {"tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"}
CORS_METHODS = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
CORS_HEADERS = "Content-Type, Last-Event-ID, Authorization"


class ApiError(Exception):
    """Error already mapped to the Deskstaff JSON error envelope."""

    def __init__(self, status: int, message: str, code: str = "bad_request"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def error_body(code: str, message: str, errors: list | None = None) -> dict:
    body = {"error": {"code": code, "message": message}}
    if errors:
        body["error"]["errors"] = errors
    return body


def json_response(payload, status_code: int = 200) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=payload)


async def read_json(request: Request) -> dict:
    """Read a JSON object body with the same rules as the legacy HTTP handler."""
    length_header = request.headers.get("content-length")
    if length_header and length_header.isdigit() and int(length_header) > MAX_BODY_BYTES:
        raise ApiError(413, "请求体过大", "payload_too_large")
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise ApiError(413, "请求体过大", "payload_too_large")
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApiError(400, "请求体不是合法的 UTF-8 JSON") from exc
    if not isinstance(data, dict):
        raise ApiError(400, "请求体必须是 JSON 对象")
    return data


def allowed_cors_origin(origin: str | None, extra_origins: set[str] | None = None) -> str | None:
    """Allow loopback web clients (any port) and Tauri clients; never public origins."""
    value = (origin or "").strip().rstrip("/")
    if not value:
        return None
    if value in TAURI_ORIGINS or (extra_origins and value in extra_origins):
        return value
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme in {"http", "https"} and (parts.hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}:
        return value
    return None
