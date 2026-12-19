"""Minimal dependency-free RFC 6455 WebSocket client used for remote model APIs.

Only the client subset needed by the MiniCPM Realtime adapter is implemented:
HTTP/1.1 Upgrade over ``ws://`` / ``wss://``, masked text frames, fragmented
frames, ping/pong, close frames and deadline-aware reads. No third-party
packages are required.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import socket
import ssl
import struct
import threading
import time
from urllib.parse import urlsplit

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocketError(RuntimeError):
    """Handshake or protocol failure."""


class WebSocketClosed(WebSocketError):
    def __init__(self, code: int | None = None, reason: str = "", *, raw_code: int | None = None,
                 valid_code: bool = True):
        self.code = code
        self.reason = reason
        self.raw_code = raw_code if raw_code is not None else code
        self.valid_code = valid_code
        if not valid_code:
            text = f"WebSocket 已关闭（远端关闭，非标准关闭码 {self.raw_code}，{reason or '无原因'}）"
        elif code is None:
            text = f"WebSocket 已关闭（远端关闭，无状态码，{reason or '无原因'}）"
        else:
            text = f"WebSocket 已关闭（code={code}, reason={reason or '无'}）"
        super().__init__(text)


def _safe_close_reason(raw: bytes) -> tuple[str, bool]:
    """Return (display_reason, looks_text). Binary/base64 blobs are summarised, never dumped."""
    if not raw:
        return "", True
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return f"<binary {len(raw)} bytes>", False
    if len(text) > 300:
        return f"<non-text reason {len(raw)} bytes>", False
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\t ")
    if printable / max(1, len(text)) < 0.8:
        return f"<non-text reason {len(raw)} bytes>", False
    if len(text) >= 16 and all(ch.isalnum() or ch in "+/=-_" for ch in text):
        return f"<non-text reason {len(raw)} bytes>", False
    return text, True


class WebSocketTimeout(WebSocketError):
    pass


class WebSocketCancelled(WebSocketError):
    pass


class WebSocketConnection:
    def __init__(self, sock: socket.socket, buffered: bytes = b""):
        self.sock = sock
        try:
            # Non-blocking I/O + explicit select deadlines. Never mutate the socket
            # timeout from the reader thread: the writer shares this socket and a
            # leftover 0.25s read timeout makes sendall fail on normal backpressure.
            self.sock.setblocking(False)
        except Exception:  # noqa: BLE001
            pass
        self._buffer = bytearray(buffered)
        self._closed = False
        self._send_lock = threading.Lock()
        self.send_timeout_seconds = 60.0
        self.frame_timeout_seconds = 60.0

    # ------------------------------------------------------------ low level
    def _ssl_pending(self) -> int:
        pending = getattr(self.sock, "pending", None)
        if pending is None:
            return 0
        try:
            return int(pending())
        except Exception:  # noqa: BLE001
            return 0

    def _read_exact(self, n: int, deadline: float, cancel_event=None) -> bytes:
        while len(self._buffer) < n:
            if cancel_event is not None and cancel_event.is_set():
                raise WebSocketCancelled("cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebSocketTimeout("读取 WebSocket 帧超时")
            wait = min(0.25, remaining)
            if self._ssl_pending() <= 0:
                try:
                    readable, _, _ = select.select([self.sock], [], [], wait)
                except (OSError, ValueError) as exc:
                    raise WebSocketClosed(None, "连接已失效") from exc
                if not readable:
                    continue
            try:
                chunk = self.sock.recv(65536)
            except (BlockingIOError, InterruptedError, ssl.SSLWantReadError, ssl.SSLWantWriteError):
                continue
            except OSError as exc:
                raise WebSocketClosed(None, "连接被远端关闭") from exc
            if not chunk:
                raise WebSocketClosed(None, "连接被远端关闭")
            self._buffer.extend(chunk)
        data = bytes(self._buffer[:n])
        del self._buffer[:n]
        return data

    def _send_all(self, data: bytes) -> None:
        view = memoryview(data)
        offset = 0
        deadline = time.monotonic() + max(1.0, float(self.send_timeout_seconds))
        while offset < len(view):
            if self._closed:
                raise WebSocketError("WebSocket 已关闭，无法发送帧")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebSocketTimeout("发送 WebSocket 帧超时")
            try:
                _, writable, _ = select.select([], [self.sock], [], min(0.25, remaining))
            except (OSError, ValueError) as exc:
                raise WebSocketError(f"WebSocket 连接不可写：{type(exc).__name__}") from exc
            if not writable:
                continue
            try:
                sent = self.sock.send(view[offset:])
            except (BlockingIOError, InterruptedError, ssl.SSLWantWriteError):
                continue
            except ssl.SSLWantReadError:
                try:
                    select.select([self.sock], [], [], min(0.05, max(0.0, deadline - time.monotonic())))
                except (OSError, ValueError):
                    pass
                continue
            except OSError as exc:
                raise WebSocketError(f"发送 WebSocket 帧失败：{exc}") from exc
            if sent <= 0:
                raise WebSocketError("发送 WebSocket 帧失败：对端不可写")
            offset += sent

    def _send_frame(self, opcode: int, payload: bytes, lock_timeout: float | None = None) -> None:
        header = bytearray()
        header.append(0x80 | (opcode & 0x0F))  # FIN + opcode
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        mask = os.urandom(4)
        header.extend(mask)
        masked = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))
        frame = bytes(header) + masked
        if lock_timeout is None:
            acquired = self._send_lock.acquire()
        else:
            acquired = self._send_lock.acquire(timeout=lock_timeout)
        if not acquired:
            raise WebSocketTimeout("等待发送锁超时")
        try:
            if self._closed:
                raise WebSocketError("WebSocket 已关闭，无法发送帧")
            self._send_all(frame)
        finally:
            self._send_lock.release()

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, str(text).encode("utf-8"))

    def send_json(self, obj) -> None:
        self.send_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

    def send_close(self, code: int = 1000) -> None:
        try:
            self._send_frame(0x8, struct.pack("!H", code), lock_timeout=0.3)
        except Exception:  # noqa: BLE001 - best effort close
            pass

    def recv_text(self, deadline: float | None = None, cancel_event=None) -> str:
        """Return the next complete text message, handling ping/close internally.

        ``deadline`` only bounds the idle wait for the *start* of a message. Once the
        two header bytes of a frame are consumed, the payload (and continuation
        fragments) are read to completion under ``frame_timeout_seconds``; raising
        the idle timeout mid-frame used to leave the byte stream desynchronised, so
        remaining bytes of a large audio payload were misread as frame headers /
        bogus close frames exactly while the model was producing audio output.
        """
        if deadline is None:
            deadline = time.monotonic() + 30.0
        fragments: list[bytes] = []
        frame_deadline: float | None = None
        while True:
            header_deadline = frame_deadline if frame_deadline is not None else deadline
            first = self._read_exact(2, header_deadline, cancel_event)
            if frame_deadline is None:
                frame_deadline = time.monotonic() + max(5.0, float(self.frame_timeout_seconds))
            b1, b2 = first[0], first[1]
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            try:
                if length == 126:
                    length = struct.unpack("!H", self._read_exact(2, frame_deadline, cancel_event))[0]
                elif length == 127:
                    length = struct.unpack("!Q", self._read_exact(8, frame_deadline, cancel_event))[0]
                if length > 32 * 1024 * 1024:
                    raise WebSocketError("WebSocket 帧过大")
                mask = self._read_exact(4, frame_deadline, cancel_event) if masked else b""
                payload = self._read_exact(length, frame_deadline, cancel_event) if length else b""
            except WebSocketTimeout as exc:
                # A mid-frame timeout corrupts framing; surface it as a fatal
                # connection error (not the retryable idle WebSocketTimeout).
                raise WebSocketError("WebSocket 帧读取超时，连接帧流已失效") from exc
            if masked:
                payload = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))

            if opcode == 0x8:  # close
                raw_code, reason = None, ""
                if len(payload) >= 2:
                    raw_code = struct.unpack("!H", payload[:2])[0]
                    reason, _looks_text = _safe_close_reason(payload[2:])
                valid_code = (
                    raw_code is not None and 1000 <= raw_code <= 4999
                    and raw_code not in {1004, 1005, 1006, 1015}
                )
                try:
                    self.send_close()
                except Exception:  # noqa: BLE001
                    pass
                self._closed = True
                raise WebSocketClosed(raw_code if valid_code else None, reason,
                                      raw_code=raw_code, valid_code=valid_code)
            if opcode == 0x9:  # ping
                try:
                    self._send_frame(0xA, payload)
                except Exception:  # noqa: BLE001
                    pass
                if not fragments:
                    frame_deadline = None
                continue
            if opcode == 0xA:  # pong
                if not fragments:
                    frame_deadline = None
                continue
            if opcode == 0x2:  # binary (not used by this API)
                if not fragments:
                    frame_deadline = None
                continue
            if opcode in (0x1, 0x0):
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")
                frame_deadline = time.monotonic() + max(5.0, float(self.frame_timeout_seconds))
                continue
            # Unknown opcode: ignore rather than desynchronise framing (already consumed payload).
            if not fragments:
                frame_deadline = None

    def close(self) -> None:
        self._closed = True
        try:
            self.sock.close()
        except Exception:  # noqa: BLE001
            pass


def connect_websocket(url: str, headers: dict | None = None, timeout: float = 15.0) -> WebSocketConnection:
    parsed = urlsplit(url)
    if parsed.scheme not in {"ws", "wss"}:
        raise WebSocketError(f"仅支持 ws:// 或 wss:// 地址：{url!r}")
    host = parsed.hostname
    if not host:
        raise WebSocketError("WebSocket 地址缺少主机名")
    port = parsed.port or (443 if parsed.scheme == "wss" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    host_header = host if port in (80, 443) else f"{host}:{port}"
    if parsed.scheme == "wss" and port == 443:
        host_header = host

    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as exc:
        raise WebSocketError(f"无法连接 {host}:{port}：{exc}") from exc
    if parsed.scheme == "wss":
        try:
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=host)
        except (ssl.SSLError, OSError) as exc:
            try:
                sock.close()
            except Exception:  # noqa: BLE001
                pass
            raise WebSocketError(f"TLS 握手失败：{exc}") from exc

    key = base64.b64encode(os.urandom(16)).decode("ascii")
    lines = [
        f"GET {path} HTTP/1.1",
        f"Host: {host_header}",
        "Upgrade: websocket",
        "Connection: Upgrade",
        f"Sec-WebSocket-Key: {key}",
        "Sec-WebSocket-Version: 13",
        "User-Agent: ChiefOfStaff-Demo/1.0",
    ]
    for name, value in (headers or {}).items():
        if name.lower() in {"host", "upgrade", "connection", "sec-websocket-key", "sec-websocket-version"}:
            continue
        lines.append(f"{name}: {value}")
    request = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")
    try:
        sock.sendall(request)
        raw = bytearray()
        deadline = time.monotonic() + timeout
        while b"\r\n\r\n" not in raw:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebSocketTimeout("WebSocket 握手超时")
            sock.settimeout(min(0.5, max(0.02, remaining)))
            chunk = sock.recv(4096)
            if not chunk:
                raise WebSocketError("WebSocket 握手期间连接被关闭")
            raw.extend(chunk)
            if len(raw) > 64 * 1024:
                raise WebSocketError("WebSocket 握手响应过大")
    except (OSError, WebSocketError) as exc:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass
        if isinstance(exc, WebSocketError):
            raise
        raise WebSocketError(f"WebSocket 握手失败：{exc}") from exc

    head, _, rest = bytes(raw).partition(b"\r\n\r\n")
    head_lines = head.decode("iso-8859-1", errors="replace").split("\r\n")
    status_line = head_lines[0] if head_lines else ""
    parts = status_line.split(" ", 2)
    if len(parts) < 2 or parts[1] != "101":
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass
        # Do not echo arbitrary response bodies; keep the status line only.
        raise WebSocketError(f"WebSocket 握手被拒绝：{status_line[:160]}")
    response_headers = {}
    for line in head_lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            response_headers[k.strip().lower()] = v.strip()
    expected = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
    if response_headers.get("sec-websocket-accept") != expected:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass
        raise WebSocketError("WebSocket 握手校验失败（Sec-WebSocket-Accept 不匹配）")
    return WebSocketConnection(sock, rest)
