"""Dependency-free HTTP server: JSON API, SSE event stream, and static dashboard."""
from __future__ import annotations

import json
import mimetypes
import queue
import re
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .agent import CompanionService
from .chief_server import dispatch_chief_routes
from .config import PROJECT_ROOT
from .memory_service import MemoryBackendError
from .protocol import make_chunks, parse_protocol_chunks

WEB_DIR = PROJECT_ROOT / "web"
TRACE_ID_RE = re.compile(r"^/api/traces/([A-Za-z0-9_\-]+)$")
MEMORY_ID_RE = re.compile(r"^/api/memories/(\d+)$")
MAX_BODY_BYTES = 2 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, status: int, message: str, code: str = "bad_request"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class CompanionHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        """Suppress benign client-disconnect noise (browser closing SSE / reloading pages)."""
        import sys
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
            return
        super().handle_error(request, client_address)

    def __init__(self, address, service: CompanionService, web_dir: Path = WEB_DIR, verbose: bool = False,
                 chief=None, demo_agent=None, cors_origins=None):
        super().__init__(address, CompanionHandler)
        self.service = service
        self.chief = chief
        self.demo_agent = demo_agent
        self.web_dir = Path(web_dir)
        self.verbose = verbose
        self.cors_origins = {str(item).rstrip("/") for item in (cors_origins or []) if str(item).strip()} | {
            "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost",
        }
        self.stop_event = threading.Event()


class CompanionHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CompanionLab/1.0"

    # ------------------------------------------------------------ utilities
    def log_message(self, fmt, *args):
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def handle(self):
        # BaseHTTPRequestHandler.handle_one_request lets Windows ConnectionAbortedError
        # (WinError 10053) escape when a browser reloads/closes SSE connections.
        try:
            super().handle()
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, ConnectionError, TimeoutError):
            self.close_connection = True

    # ------------------------------------------------ CORS for external clients
    def _cors_origin(self):
        """Allow loopback web clients (any port) and Tauri desktop clients; never public origins."""
        origin = (self.headers.get("Origin") or "").strip().rstrip("/")
        if not origin:
            return None
        if origin in getattr(self.server, "cors_origins", set()):
            return origin
        try:
            parts = urlsplit(origin)
        except ValueError:
            return None
        if parts.scheme in {"http", "https"} and (parts.hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}:
            return origin
        return None

    def _write_cors_headers(self):
        origin = self._cors_origin()
        if not origin:
            return
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Last-Event-ID, Authorization")
        self.send_header("Access-Control-Max-Age", "600")

    def _send_bytes(self, status: int, body: bytes, content_type: str, cache: str = "no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self._write_cors_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            return {}
        try:
            length = int(length_header)
        except ValueError as exc:
            raise ApiError(400, "Content-Length 无效") from exc
        if length < 0 or length > MAX_BODY_BYTES:
            raise ApiError(413, "请求体过大", "payload_too_large")
        raw = self.rfile.read(length) if length else b""
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "请求体不是合法的 UTF-8 JSON") from exc
        if not isinstance(data, dict):
            raise ApiError(400, "请求体必须是 JSON 对象")
        return data

    def _serve_static(self, path: str):
        if path in {"/", "/index.html"}:
            file_path = self.server.web_dir / "index.html"
        elif path in {"/chief", "/chief/", "/chief.html", "/chief/debug", "/chief/debug/",
                      "/chief/proactive", "/chief/proactive/", "/chief-debug.html"}:
            file_path = self.server.web_dir / "chief.html"
        elif path.startswith("/assets/"):
            name = path[len("/assets/"):]
            if not name or "/" in name or "\\" in name or ".." in name:
                raise ApiError(404, "资源不存在", "not_found")
            file_path = self.server.web_dir / name
        else:
            raise ApiError(404, "页面不存在", "not_found")
        try:
            resolved = file_path.resolve()
            resolved.relative_to(self.server.web_dir.resolve())
            data = resolved.read_bytes()
        except (OSError, ValueError) as exc:
            raise ApiError(404, "资源不存在", "not_found") from exc
        mime = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
        if resolved.suffix == ".js":
            mime = "text/javascript"
        if resolved.suffix in {".html", ".css", ".js"}:
            mime += "; charset=utf-8"
        self._send_bytes(200, data, mime)

    # ------------------------------------------------------------- SSE stream
    def _serve_sse(self):
        hub = self.server.service.hub
        subscriber = hub.subscribe()
        self.close_connection = True
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self._write_cors_headers()
            self.end_headers()
            self.wfile.write(b": connected to companion lab\n\n")
            self.wfile.flush()
            while not self.server.stop_event.is_set():
                try:
                    event = subscriber.get(timeout=10)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                if not isinstance(event, dict):
                    continue
                seq = event.get("seq", 0)
                payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                message = f"id: {seq}\ndata: {payload}\n\n".encode("utf-8")
                self.wfile.write(message)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            hub.unsubscribe(subscriber)

    # --------------------------------------------------------------- GET
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("GET")

    # -------------------------------------------------------------- POST
    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self._write_cors_headers()
        self.end_headers()

    def _dispatch(self, method: str):
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        service: CompanionService = self.server.service
        if path.startswith("/api/chief/") or path.startswith("/demo-agent/") or path == "/demo-a2a":
            if dispatch_chief_routes(self, method, path, query):
                return
        try:
            if method == "GET":
                if path == "/api/stream":
                    self._serve_sse()
                    return
                if path == "/favicon.ico":
                    self._send_bytes(204, b"", "image/x-icon")
                    return
                if not path.startswith("/api/"):
                    self._serve_static(path)
                    return
                if path == "/api/health":
                    memory_status = service.get_memory_status()
                    self._send_json(200, {
                        "ok": True, "service": "companion-demo", "version": "1.1.0",
                        "session_id": service.session_id,
                        "provider": service.config["model"].get("provider"),
                        "is_mock": service.config["model"].get("provider") == "mock",
                        "generating": service.is_generating(),
                        "subscribers": service.hub.subscriber_count,
                        "memory_ready": bool(memory_status.get("ready")),
                        "embedding_provider": memory_status["embedding"]["provider"],
                        "embedding_model": memory_status["embedding"]["model"],
                        "extraction_provider": memory_status["extraction"]["provider"],
                    })
                    return
                if path == "/api/bootstrap":
                    self._send_json(200, service.get_bootstrap())
                    return
                if path == "/api/working":
                    self._send_json(200, {"working_memory": service.store.get_working(service.session_id)})
                    return
                if path == "/api/memory/status":
                    self._send_json(200, service.get_memory_status())
                    return
                if path == "/api/memories":
                    type_ = (query.get("type") or [None])[0]
                    if type_ in {"", "all", "none"}:
                        type_ = None
                    if type_ is not None and type_ not in {"semantic", "episodic", "procedural"}:
                        raise ApiError(400, "type 参数无效")
                    q = (query.get("q") or [""])[0]
                    try:
                        limit = max(1, min(500, int((query.get("limit") or ["200"])[0])))
                    except ValueError as exc:
                        raise ApiError(400, "limit 参数无效") from exc
                    items = service.store.get_memories(type_=type_, q=q, limit=limit)
                    self._send_json(200, {"memories": items, "query": q, "type": type_})
                    return
                if path == "/api/memory/ops":
                    try:
                        limit = max(1, min(200, int((query.get("limit") or ["30"])[0])))
                    except ValueError as exc:
                        raise ApiError(400, "limit 参数无效") from exc
                    self._send_json(200, {"operations": service.store.list_memory_ops(limit)})
                    return
                if path == "/api/traces":
                    kind = (query.get("kind") or [None])[0]
                    if kind in {"", "all"}:
                        kind = None
                    try:
                        limit = max(1, min(200, int((query.get("limit") or ["60"])[0])))
                    except ValueError as exc:
                        raise ApiError(400, "limit 参数无效") from exc
                    self._send_json(200, {"traces": service.store.list_traces(limit=limit, kind=kind)})
                    return
                match = TRACE_ID_RE.match(path)
                if match:
                    trace = service.store.get_trace(match.group(1))
                    if not trace:
                        raise ApiError(404, "调用轨迹不存在", "not_found")
                    self._send_json(200, {"trace": trace})
                    return
                if path == "/api/feed":
                    try:
                        after = max(0, int((query.get("after") or ["0"])[0]))
                        limit = max(1, min(500, int((query.get("limit") or ["200"])[0])))
                    except ValueError as exc:
                        raise ApiError(400, "after/limit 参数无效") from exc
                    self._send_json(200, {
                        "events": service.store.get_feed(after=after, limit=limit),
                        "latest_seq": service.store.last_feed_seq(),
                    })
                    return
                if path == "/api/session":
                    self._send_json(200, {"session": service.store.get_session(service.session_id)})
                    return
                raise ApiError(404, "接口不存在", "not_found")

            # --------------------------- mutating routes ---------------------------
            if path == "/api/perception":
                data = self._read_json()
                result = service.observe_event(data)
                self._send_json(200, result)
                return
            if path == "/api/chat":
                data = self._read_json()
                if not isinstance(data.get("message"), str):
                    raise ApiError(400, "message 必须是字符串")
                result = service.chat(data["message"])
                self._send_json(200, result)
                return
            if path == "/api/interrupt":
                self._read_json()
                self._send_json(200, service.interrupt())
                return
            if path == "/api/memory/consolidate":
                self._read_json()
                self._send_json(200, service.consolidate())
                return
            if path == "/api/memory/search":
                data = self._read_json()
                query = data.get("query")
                if not isinstance(query, str):
                    raise ApiError(400, "query 必须是字符串")
                type_ = data.get("type")
                if type_ is not None and not isinstance(type_, str):
                    raise ApiError(400, "type 必须是字符串")
                for flag in ("include_context", "record_access"):
                    if flag in data and not isinstance(data[flag], bool):
                        raise ApiError(400, f"{flag} 必须是布尔值")
                result = service.search_memory(
                    query,
                    top_k=data.get("top_k"),
                    type_=type_,
                    include_context=data.get("include_context", True),
                    record_access=data.get("record_access", True),
                )
                self._send_json(200, result)
                return
            if path == "/api/memory/reindex":
                data = self._read_json()
                reason = data.get("reason")
                if reason is not None and not isinstance(reason, str):
                    raise ApiError(400, "reason 必须是字符串")
                result = service.rebuild_memory_index(
                    (reason or "在开发控制台手动重建向量索引")[:200]
                )
                self._send_json(200, {"result": result, "status": service.get_memory_status()})
                return
            if path == "/api/memories":
                data = self._read_json()
                memory = service.create_memory(data)
                self._send_json(201, {"memory": memory})
                return
            if path == "/api/session/new":
                data = self._read_json()
                result = service.new_session(str(data.get("title") or "新会话"))
                self._send_json(200, result)
                return
            if path == "/api/working/clear":
                self._read_json()
                self._send_json(200, {"working_memory": service.clear_working()})
                return
            if path == "/api/reset":
                self._read_json()
                self._send_json(200, service.reset_demo())
                return
            if path == "/api/protocol/parse":
                data = self._read_json()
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
                    result = parse_protocol_chunks(chunks)
                else:
                    result = parse_protocol_chunks(make_chunks(raw))
                self._send_json(200, result)
                return
            if path == "/api/settings":
                data = self._read_json()
                settings = service.update_settings(data)
                self._send_json(200, {"settings": settings})
                return

            match = MEMORY_ID_RE.match(path)
            if match:
                memory_id = int(match.group(1))
                data = self._read_json()
                if method == "PUT":
                    memory = service.update_memory(memory_id, data)
                    self._send_json(200, {"memory": memory})
                    return
                if method == "DELETE":
                    removed = service.delete_memory(memory_id)
                    self._send_json(200, {"removed": removed})
                    return
                raise ApiError(405, "请求方法不支持", "method_not_allowed")

            raise ApiError(404, "接口不存在", "not_found")
        except ApiError as exc:
            self._safe_error(exc.status, exc.message, exc.code)
        except MemoryBackendError as exc:
            self._safe_error(503, str(exc), "memory_backend_unavailable")
        except KeyError as exc:
            self._safe_error(404, str(exc.args[0] if exc.args else "资源不存在"), "not_found")
        except (ValueError, TypeError) as exc:
            self._safe_error(400, str(exc), "bad_request")
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._safe_error(500, f"{type(exc).__name__}: {exc}", "internal_error")

    def _safe_error(self, status: int, message: str, code: str):
        try:
            self._send_json(status, {"error": {"code": code, "message": message}})
        except Exception:  # noqa: BLE001
            pass


def create_server(service: CompanionService, host: str = "127.0.0.1", port: int = 8765,
                  verbose: bool = False, web_dir: Path = WEB_DIR, chief=None, demo_agent=None,
                  cors_origins=None) -> CompanionHTTPServer:
    httpd = CompanionHTTPServer((host, int(port)), service, web_dir=web_dir, verbose=verbose,
                                chief=chief, demo_agent=demo_agent, cors_origins=cors_origins)
    if chief is not None and demo_agent is not None:
        actual_port = httpd.server_address[1]
        try:
            chief.ensure_demo_agent(f"http://127.0.0.1:{actual_port}")
        except Exception:  # noqa: BLE001 - demo agent registration must not block startup
            pass
    return httpd
