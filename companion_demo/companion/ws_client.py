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
import socket
import ssl
import struct
import time
from urllib.parse import urlsplit

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocketError(RuntimeError):
    """Handshake or protocol failure."""


class WebSocketClosed(WebSocketError):
    def __init__(self, code: int | None = None, reason: str = ""):
        self.code = code
        self.reason = reason
        super().__init__(f"WebSocket 已关闭（code={code}, reason={reason or '无'}）")


class WebSocketTimeout(WebSocketError):
    pass


class WebSocketCancelled(WebSocketError):
    pass


class WebSocketConnection:
    def __init__(self, sock: socket.socket, buffered: bytes = b""):
        self.sock = sock
        self._buffer = bytearray(buffered)
        self._closed = False

    # ------------------------------------------------------------ low level
    def _read_exact(self, n: int, deadline: float, cancel_event=None) -> bytes:
        while len(self._buffer) < n:
            if cancel_event is not None and cancel_event.is_set():
                raise WebSocketCancelled("cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebSocketTimeout("读取 WebSocket 帧超时")
            self.sock.settimeout(min(0.25, max(0.02, remaining)))
            try:
                chunk = self.sock.recv(65536)
            except (socket.timeout, TimeoutError, ssl.SSLWantReadError):
                continue
            if not chunk:
                raise WebSocketClosed(None, "连接被远端关闭")
            self._buffer.extend(chunk)
        data = bytes(self._buffer[:n])
        del self._buffer[:n]
        return data

    def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._closed:
            raise WebSocketError("WebSocket 已关闭，无法发送帧")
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
        self.sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self._send_frame(0x1, str(text).encode("utf-8"))

    def send_json(self, obj) -> None:
        self.send_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

    def send_close(self, code: int = 1000) -> None:
        try:
            self._send_frame(0x8, struct.pack("!H", code))
        except Exception:  # noqa: BLE001 - best effort close
            pass

    def recv_text(self, deadline: float | None = None, cancel_event=None) -> str:
        """Return the next complete text message, handling ping/close internally."""
        if deadline is None:
            deadline = time.monotonic() + 30.0
        fragments: list[bytes] = []
        while True:
            first = self._read_exact(2, deadline, cancel_event)
            b1, b2 = first[0], first[1]
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2, deadline, cancel_event))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8, deadline, cancel_event))[0]
            if length > 32 * 1024 * 1024:
                raise WebSocketError("WebSocket 帧过大")
            mask = self._read_exact(4, deadline, cancel_event) if masked else b""
            payload = self._read_exact(length, deadline, cancel_event) if length else b""
            if masked:
                payload = bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload))

            if opcode == 0x8:  # close
                code, reason = None, ""
                if len(payload) >= 2:
                    code = struct.unpack("!H", payload[:2])[0]
                    reason = payload[2:].decode("utf-8", errors="replace")
                self._closed = True
                try:
                    self.send_close()
                except Exception:  # noqa: BLE001
                    pass
                raise WebSocketClosed(code, reason)
            if opcode == 0x9:  # ping
                try:
                    self._send_frame(0xA, payload)
                except Exception:  # noqa: BLE001
                    pass
                continue
            if opcode == 0xA:  # pong
                continue
            if opcode == 0x2:  # binary (not used by this API)
                continue
            if opcode in (0x1, 0x0):
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8", errors="replace")
                continue
            # Unknown opcode: ignore rather than desynchronise framing (already consumed payload).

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
