"""Map existing domain exceptions onto Deskstaff's JSON error envelope."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from companion.hackson_model import ModelBusy
from companion.memory_service import MemoryBackendError
from companion.personas import PersonaValidationError

from .common import ApiError, error_body


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status, content=error_body(exc.code, exc.message))

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        details = [str(item.get("msg", item)) for item in exc.errors()]
        return JSONResponse(status_code=400, content=error_body("bad_request", "请求参数不合法", details))

    @app.exception_handler(PersonaValidationError)
    async def _persona(_: Request, exc: PersonaValidationError):
        return JSONResponse(status_code=400, content=error_body("persona_invalid", str(exc), list(exc.errors)))

    @app.exception_handler(ModelBusy)
    async def _busy(_: Request, exc: ModelBusy):
        return JSONResponse(status_code=409, content=error_body("model_busy", str(exc)))

    @app.exception_handler(MemoryBackendError)
    async def _memory(_: Request, exc: MemoryBackendError):
        return JSONResponse(status_code=503, content=error_body("memory_backend_unavailable", str(exc)))

    @app.exception_handler(KeyError)
    async def _missing(_: Request, exc: KeyError):
        message = str(exc.args[0]) if exc.args else "资源不存在"
        return JSONResponse(status_code=404, content=error_body("not_found", message))

    @app.exception_handler(ValueError)
    async def _bad(_: Request, exc: ValueError):
        return JSONResponse(status_code=400, content=error_body("bad_request", str(exc)))

    @app.exception_handler(RuntimeError)
    async def _upstream(_: Request, exc: RuntimeError):
        return JSONResponse(status_code=502, content=error_body("upstream_error", str(exc)))

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            code, message = "not_found", "接口不存在"
        elif exc.status_code == 405:
            code, message = "method_not_allowed", "请求方法不支持"
        else:
            code, message = "bad_request", str(exc.detail)
        return JSONResponse(status_code=exc.status_code, content=error_body(code, message),
                            headers=getattr(exc, "headers", None))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        return JSONResponse(status_code=500,
                            content=error_body("internal_error", f"{type(exc).__name__}: {exc}"))
