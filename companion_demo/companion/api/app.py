"""FastAPI application factory for Deskstaff.

The app is a thin access layer: routing, request parsing, error envelope,
CORS, request ids/logging and SSE transport. Business logic stays in the
existing service modules (ChiefService, dashboard, MemoryModule, ...).
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import Response

from companion.chief import IMPLEMENTATION_VERSION
from companion.logging_setup import (
    access_logger,
    configure_logging,
    reset_request_id,
    bind_request_id,
)

from .common import CORS_HEADERS, CORS_METHODS, allowed_cors_origin
from .deps import build_services
from .errors import install_error_handlers
from .routers import a2a, chat, dashboard, demo_a2a, legacy, memory, meta, personas, proactive, realtime, tasks


def _prewarm_asr() -> None:
    try:
        from companion.call_asr import prewarm

        prewarm()
    except Exception:  # noqa: BLE001 - optional local ASR must never block startup
        pass


def create_app(config: dict, *, db_path=None, reset: bool = False, port: int | None = None,
               verbose: bool = False) -> FastAPI:
    configure_logging(logging.INFO if verbose else logging.WARNING)
    services = build_services(config, db_path=db_path, reset=reset, port=port)
    server_cfg = config.get("server") or {}
    cors_origins = {
        str(item).rstrip("/") for item in (server_cfg.get("cors_origins") or []) if str(item).strip()
    }

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        provider = str((config.get("model") or {}).get("provider", "")).lower()
        if provider == "hackson":
            threading.Thread(target=_prewarm_asr, name="call-asr", daemon=True).start()
        try:
            yield
        finally:
            services.close()

    app = FastAPI(
        title="Deskstaff API",
        version=IMPLEMENTATION_VERSION,
        description="Local-first desktop companion backend (FastAPI access layer).",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
        redirect_slashes=False,
    )
    app.state.config = config
    app.state.services = services
    app.state.port = port or int(server_cfg.get("port", 8765))
    app.state.cors_origins = cors_origins

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        rid, token = bind_request_id(request.headers.get("x-request-id"))
        started = time.perf_counter()
        allowed_origin = allowed_cors_origin(request.headers.get("origin"), cors_origins)
        try:
            if request.method == "OPTIONS":
                response = Response(status_code=204)
            else:
                response = await call_next(request)
            duration = round((time.perf_counter() - started) * 1000, 1)
            access_logger().info(
                "request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": duration,
                },
            )
            if allowed_origin:
                response.headers["Access-Control-Allow-Origin"] = allowed_origin
                response.headers["Vary"] = "Origin"
                response.headers["Access-Control-Allow-Methods"] = CORS_METHODS
                response.headers["Access-Control-Allow-Headers"] = CORS_HEADERS
                response.headers["Access-Control-Max-Age"] = "600"
            response.headers["X-Request-ID"] = rid
            return response
        except Exception:  # noqa: BLE001
            access_logger().exception(
                "unhandled_exception",
                extra={"method": request.method, "path": request.url.path},
            )
            raise
        finally:
            reset_request_id(token)

    install_error_handlers(app)
    for module in (meta, dashboard, chat, memory, tasks, personas, realtime, proactive, a2a, demo_a2a, legacy):
        app.include_router(module.router)
    return app
