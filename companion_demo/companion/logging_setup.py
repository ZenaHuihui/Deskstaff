"""Structured JSON logging and request-scoped correlation ids."""
from __future__ import annotations

import contextvars
import json
import logging
import sys
import uuid
from datetime import datetime, timezone

_request_id: contextvars.ContextVar[str] = contextvars.ContextVar("deskstaff_request_id", default="")
_access = logging.getLogger("deskstaff.access")


def set_request_id(value: str | None = None) -> str:
    rid = str(value or "").strip()[:80] or uuid.uuid4().hex[:16]
    _request_id.set(rid)
    return rid


def bind_request_id(value: str | None = None) -> tuple[str, contextvars.Token]:
    """Set the request id and return it together with the context token."""
    rid = str(value or "").strip()[:80] or uuid.uuid4().hex[:16]
    return rid, _request_id.set(rid)


def get_request_id() -> str:
    return _request_id.get()


def reset_request_id(token) -> None:
    _request_id.reset(token)


class JsonFormatter(logging.Formatter):
    """One JSON object per log line; never includes request/response bodies."""

    EXTRA_FIELDS = ("method", "path", "status", "duration_ms", "task_id", "session_id")

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        rid = _request_id.get()
        if rid:
            payload["request_id"] = rid
        for field in self.EXTRA_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str | int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for name in ("uvicorn.error", "uvicorn.access", "httpx", "httpcore"):
        logger = logging.getLogger(name)
        logger.handlers[:] = []
        logger.propagate = False
        logger.setLevel(logging.WARNING)


def access_logger() -> logging.Logger:
    return _access
