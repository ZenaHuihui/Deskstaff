"""Tests for the remote MiniCPM-o-4.5-Realtime WebSocket adapter (local fake server)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import threading
import unittest

from companion.config import deep_merge
from companion.model_adapters import GenerationCancelled, build_adapters
from companion.remote_model import MiniCPMRealtimeAdapter, is_minicpm_provider
from tests.helpers import minimal_config


def _server_send(sock, opcode: int, payload: bytes = b""):
    head = bytearray([0x80 | opcode])
    n = len(payload)
    if n < 126:
        head.append(n)
    elif n < 65536:
        head.append(126)
        head.extend(struct.pack("!H", n))
    else:
        head.append(127)
        head.extend(struct.pack("!Q", n))
    sock.sendall(bytes(head) + payload)


class _WSConn:
    def __init__(self, sock, buffered=b""):
        self.sock = sock
        self.buf = bytearray(buffered)

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise EOFError
            self.buf.extend(chunk)
        data = bytes(self.buf[:n])
        del self.buf[:n]
        return data

    def send_json(self, obj):
        _server_send(self.sock, 0x1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def recv_json(self, timeout=3.0):
        self.sock.settimeout(timeout)
        fragments = []
        while True:
            b1, b2 = self._read(2)
            fin, opcode = bool(b1 & 0x80), b1 & 0x0F
            masked, length = bool(b2 & 0x80), b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if masked else b""
            payload = self._read(length) if length else b""
            if masked:
                payload = bytes(c ^ mask[i % 4] for i, c in enumerate(payload))
            if opcode in (0x1, 0x0):
                fragments.append(payload)
                if fin:
                    return json.loads(b"".join(fragments).decode("utf-8"))
            elif opcode == 0x8:
                return None
            elif opcode == 0x9:
                _server_send(self.sock, 0xA, payload)


class FakeRealtimeServer(threading.Thread):
    def __init__(self, script=None):
        super().__init__(daemon=True)
        self.script = script
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(2)
        self.port = self.sock.getsockname()[1]
        self.headers = {}
        self.path = ""
        self.received = []
        self.error = None

    def run(self):
        try:
            conn, _ = self.sock.accept()
            conn.settimeout(3.0)
            raw = b""
            while b"\r\n\r\n" not in raw:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                raw += chunk
            head, _, rest = raw.partition(b"\r\n\r\n")
            lines = head.decode("iso-8859-1").split("\r\n")
            parts = lines[0].split(" ")
            self.path = parts[1] if len(parts) > 1 else ""
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    self.headers[k.strip().lower()] = v.strip()
            accept = base64.b64encode(hashlib.sha1(
                (self.headers.get("sec-websocket-key", "") + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
            ).digest()).decode("ascii")
            conn.sendall((
                "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            ).encode("ascii"))
            ws = _WSConn(conn, rest)
            if self.script:
                self.script(self, ws)
            else:
                default_script(self, ws)
            try:
                conn.close()
            except OSError:
                pass
        except Exception as exc:  # noqa: BLE001
            self.error = exc
        finally:
            try:
                self.sock.close()
            except OSError:
                pass


def default_script(server, ws):
    ws.send_json({"type": "session.queued", "position": 1, "estimated_wait_s": 2})
    ws.send_json({"type": "session.queue_update", "position": 0, "estimated_wait_s": 0})
    ws.send_json({"type": "session.queue_done"})
    server.received.append(ws.recv_json())
    ws.send_json({"type": "session.created", "session_id": "sess_test", "mode": "turn_based", "metrics": {}})
    server.received.append(ws.recv_json())
    ws.send_json({"type": "response.output.delta", "kind": "text", "text": "你"})
    ws.send_json({"type": "response.output.delta", "kind": "listen"})
    ws.send_json({"type": "response.output.delta", "kind": "text", "text": "好"})
    ws.send_json({"type": "response.done", "text": "你好", "reason": "turn_end", "metrics": {"tokens": 2}})
    try:
        server.received.append(ws.recv_json(timeout=1.0))
    except Exception:  # noqa: BLE001
        pass


class MiniCPMRealtimeAdapterTests(unittest.TestCase):
    def setUp(self):
        self._old = {k: os.environ.get(k) for k in ("MAP_API_KEY", "MINICPM_API_KEY", "CPM_API_KEY")}
        for k in self._old:
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _config(self, port, **overrides):
        cfg = minimal_config()
        cfg["model"] = deep_merge(cfg["model"], {
            "provider": "minicpm_realtime",
            "realtime": {
                "ws_url": f"ws://127.0.0.1:{port}/v1/realtime?mode=chat&model=MiniCPM-o-4.5-Realtime",
                "model": "MiniCPM-o-4.5-Realtime",
                "api_key_env": "MAP_API_KEY",
                "timeout_seconds": 5,
                "connect_timeout_seconds": 3,
                "max_queue_wait_seconds": 5,
                "max_tokens": 123,
            },
            "offline": {"max_tokens": 456},
        })
        if overrides:
            cfg = deep_merge(cfg, overrides)
        return cfg

    def test_chat_protocol_headers_messages_and_stream(self):
        server = FakeRealtimeServer()
        server.start()
        os.environ["MAP_API_KEY"] = "test-secret-key"
        cfg = self._config(server.port)
        adapter = MiniCPMRealtimeAdapter("realtime", cfg["model"]["realtime"])
        messages = [
            {"role": "system", "content": "你是幕僚林砚"},
            {"role": "user", "content": [{"type": "text", "text": "你好"}]},
        ]
        chunks = list(adapter.stream(messages, {}))
        self.assertEqual(chunks, ["你", "好"])
        self.assertIn("Bearer test-secret-key", server.headers.get("authorization", ""))
        self.assertEqual(server.path, "/v1/realtime?mode=chat&model=MiniCPM-o-4.5-Realtime")
        self.assertTrue(adapter.last_queue is not None)
        self.assertEqual(adapter.last_session_id, "sess_test")
        init_msg, input_msg = server.received[0], server.received[1]
        self.assertEqual(init_msg, {"type": "session.init", "payload": {}})
        self.assertEqual(input_msg["type"], "input.append")
        payload = input_msg["input"]
        self.assertEqual(payload["messages"][0], {"role": "system", "content": "你是幕僚林砚"})
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "你好"})
        self.assertTrue(payload["streaming"])
        self.assertEqual(payload["generation"]["max_new_tokens"], 123)
        self.assertEqual(payload["tts"], {"enabled": False})
        # key never appears in public metadata
        meta_text = json.dumps(adapter.meta(), ensure_ascii=False)
        self.assertNotIn("test-secret-key", meta_text)
        self.assertTrue(adapter.meta()["api_key_configured"])
        self.assertEqual(adapter.meta()["api_key_source"], "MAP_API_KEY")

    def test_non_streaming_response_done_fallback_text(self):
        def script(server, ws):
            ws.send_json({"type": "session.queue_done"})
            ws.recv_json()
            ws.send_json({"type": "session.created", "session_id": "s2"})
            ws.recv_json()
            ws.send_json({"type": "response.done", "text": "非流式后备"})
            try:
                ws.recv_json(timeout=0.5)
            except Exception:
                pass

        server = FakeRealtimeServer(script)
        server.start()
        os.environ["MAP_API_KEY"] = "k"
        cfg = self._config(server.port)["model"]["realtime"]
        adapter = MiniCPMRealtimeAdapter("realtime", cfg)
        self.assertEqual(list(adapter.stream([{"role": "user", "content": "hi"}], {})), ["非流式后备"])

    def test_missing_api_key_fails_fast_without_network(self):
        cfg = self._config(1)["model"]["realtime"]
        adapter = MiniCPMRealtimeAdapter("realtime", cfg)
        self.assertFalse(adapter.meta()["api_key_configured"])
        with self.assertRaises(RuntimeError) as ctx:
            list(adapter.stream([{"role": "user", "content": "hi"}], {}))
        self.assertIn("MAP_API_KEY", str(ctx.exception))

    def test_server_error_event_is_surfaced(self):
        def script(server, ws):
            ws.send_json({"type": "session.queue_done"})
            ws.recv_json()
            ws.send_json({"type": "session.created", "session_id": "s3"})
            ws.recv_json()
            ws.send_json({"type": "error", "error": {"code": "quota_exceeded", "message": "额度不足"}})

        server = FakeRealtimeServer(script)
        server.start()
        os.environ["MAP_API_KEY"] = "k"
        cfg = self._config(server.port)["model"]["realtime"]
        adapter = MiniCPMRealtimeAdapter("realtime", cfg)
        with self.assertRaises(RuntimeError) as ctx:
            list(adapter.stream([{"role": "user", "content": "hi"}], {}))
        self.assertIn("额度不足", str(ctx.exception))

    def test_cancellation_before_start(self):
        os.environ["MAP_API_KEY"] = "k"
        cfg = self._config(1)["model"]["realtime"]
        adapter = MiniCPMRealtimeAdapter("realtime", cfg)
        event = threading.Event()
        event.set()
        with self.assertRaises(GenerationCancelled):
            list(adapter.stream([{"role": "user", "content": "hi"}], {}, cancel_event=event))

    def test_factory_builds_adapter_for_realtime_and_offline(self):
        server = FakeRealtimeServer(lambda s, ws: None)
        server.start()
        cfg = self._config(server.port)
        self.assertTrue(is_minicpm_provider(cfg["model"]["provider"]))
        realtime, offline = build_adapters(cfg)
        self.assertIsInstance(realtime, MiniCPMRealtimeAdapter)
        self.assertIsInstance(offline, MiniCPMRealtimeAdapter)
        self.assertEqual(realtime.channel, "realtime")
        self.assertEqual(offline.channel, "offline")
        self.assertEqual(offline.max_tokens, 456)


if __name__ == "__main__":
    unittest.main()
