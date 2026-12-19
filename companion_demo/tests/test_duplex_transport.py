"""Protocol tests for MiniCPMDuplexTransport against a local fake WebSocket server."""
from __future__ import annotations

import base64
import json
import os
import struct
import time
import unittest

from companion.duplex import DuplexTransportError, MiniCPMDuplexTransport
from tests.test_ws_remote import FakeRealtimeServer, _server_send


def _audio_b64():
    return base64.b64encode(struct.pack("<4f", 0.0, 0.0, 0.0, 0.0)).decode("ascii")


def duplex_script(server, ws):
    ws.send_json({"type": "session.queued", "position": 1, "estimated_wait_s": 1})
    ws.send_json({"type": "session.queue_done"})
    server.received.append(ws.recv_json())  # session.init
    ws.send_json({"type": "session.created", "session_id": "sess_dp", "mode": "full_duplex", "metrics": {}})
    while True:
        try:
            msg = ws.recv_json(timeout=2.0)
        except Exception:  # noqa: BLE001
            break
        if msg is None:
            break
        server.received.append(msg)
        if msg.get("type") == "input.append":
            ws.send_json({"type": "response.output.delta", "kind": "listen", "metrics": {}})
            ws.send_json({"type": "response.output.delta", "kind": "text", "text": "看到你了"})
            audio = base64.b64encode(struct.pack("<4f", 0.25, -0.25, 0.0, 0.0)).decode("ascii")
            ws.send_json({"type": "response.output.delta", "kind": "audio", "audio": audio})
        elif msg.get("type") == "session.close":
            ws.send_json({"type": "session.closed", "session_id": "sess_dp"})
            break


class DuplexTransportTests(unittest.TestCase):
    def setUp(self):
        self._old = os.environ.get("MAP_API_KEY")
        os.environ["MAP_API_KEY"] = "duplex-secret"

    def tearDown(self):
        if self._old is None:
            os.environ.pop("MAP_API_KEY", None)
        else:
            os.environ["MAP_API_KEY"] = self._old

    def _cfg(self, port):
        return {
            "ws_url_template": f"ws://127.0.0.1:{port}/v1/realtime?mode={{mode}}&model=MiniCPM-o-4.5-Realtime",
            "api_key_env": "MAP_API_KEY",
            "connect_timeout_seconds": 3,
            "max_queue_wait_seconds": 3,
            "flush_interval_ms": 50,
        }

    def test_video_duplex_handshake_init_input_and_outputs(self):
        server = FakeRealtimeServer(duplex_script)
        server.start()
        events = []
        closed = []
        transport = MiniCPMDuplexTransport(
            "video", self._cfg(server.port),
            {"system_prompt": "你是幕僚林砚", "config": {"generate_audio": True, "tts_enabled": True, "length_penalty": 1.0}},
            events.append, lambda kind, err: closed.append((kind, err)),
        )
        transport.start()
        self.assertEqual(transport.remote_session_id, "sess_dp")
        self.assertEqual(transport.backend_mode, "full_duplex")
        self.assertIn("/v1/realtime?mode=video&model=MiniCPM-o-4.5-Realtime", server.path)
        self.assertEqual(server.headers.get("authorization"), "Bearer duplex-secret")
        init = server.received[0]
        self.assertEqual(init["type"], "session.init")
        self.assertEqual(init["payload"]["system_prompt"], "你是幕僚林砚")
        self.assertEqual(init["payload"]["config"]["generate_audio"], True)
        self.assertEqual(init["payload"]["config"]["tts_enabled"], True)
        self.assertTrue(any(e.get("type") == "session.created" for e in events))
        self.assertEqual(closed, [])

        frame = base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 16 + b"\xff\xd9").decode("ascii")
        transport.send_input({"audio": _audio_b64(), "video_frames": [frame], "force_listen": False, "max_slice_nums": 1})
        deadline = time.time() + 3
        while time.time() < deadline and not any(e.get("kind") == "audio" for e in events):
            time.sleep(0.02)
        time.sleep(0.05)
        inputs = [m for m in server.received if isinstance(m, dict) and m.get("type") == "input.append"]
        self.assertEqual(len(inputs), 1)
        sent = inputs[0]["input"]
        self.assertEqual(sent["audio"], _audio_b64())
        self.assertEqual(sent["video_frames"], [frame])
        self.assertEqual(sent["max_slice_nums"], 1)
        self.assertEqual(sent["force_listen"], False)
        kinds = [e.get("kind") for e in events if e.get("type") == "response.output.delta"]
        self.assertEqual(kinds, ["listen", "text", "audio"])
        audio_event = next(e for e in events if e.get("kind") == "audio")
        self.assertEqual(len(base64.b64decode(audio_event["audio"])), 16)

        transport.close("user_stop")
        deadline = time.time() + 2
        while time.time() < deadline and not any(isinstance(m, dict) and m.get("type") == "session.close" for m in server.received):
            time.sleep(0.02)
        self.assertTrue(any(isinstance(m, dict) and m.get("type") == "session.close" for m in server.received))

    def test_missing_api_key_fails_with_env_hint(self):
        os.environ.pop("MAP_API_KEY", None)
        transport = MiniCPMDuplexTransport("audio", self._cfg(1), {"system_prompt": "x"}, lambda e: None, lambda k, e: None)
        with self.assertRaises(DuplexTransportError) as ctx:
            transport.start()
        self.assertIn("MAP_API_KEY", str(ctx.exception))

    def test_slow_large_output_frame_does_not_desync_into_bogus_close(self):
        def script(server, ws):
            ws.send_json({"type": "session.queue_done"})
            server.received.append(ws.recv_json())
            ws.send_json({"type": "session.created", "session_id": "sess_big", "mode": "full_duplex"})
            # A large audio delta (~160 KB base64) arriving in pieces over ~0.9s:
            # the old 0.5s idle deadline expired mid-frame, desynchronised the stream
            # and made the remaining payload look like a bogus close frame, which
            # is what kicked the session during audio output in real runs.
            msg = json.dumps({"type": "response.output.delta", "kind": "audio",
                              "audio": "A" * 160000}, ensure_ascii=False).encode("utf-8")
            head = bytearray([0x81, 127]) + struct.pack("!Q", len(msg))
            ws.sock.sendall(bytes(head))
            step = len(msg) // 5
            for i in range(5):
                ws.sock.sendall(msg[i * step:(i + 1) * step if i < 4 else len(msg)])
                time.sleep(0.18)
            try:
                ws.recv_json(timeout=1.5)
            except Exception:  # noqa: BLE001
                pass

        server = FakeRealtimeServer(script)
        server.start()
        events = []
        closed = []
        transport = MiniCPMDuplexTransport("audio", self._cfg(server.port), {"system_prompt": "x"},
                                           events.append, lambda kind, err: closed.append((kind, err)))
        transport.start()
        deadline = time.time() + 5
        while time.time() < deadline and not any(e.get("kind") == "audio" for e in events):
            time.sleep(0.02)
        time.sleep(0.1)
        audio_events = [e for e in events if e.get("kind") == "audio"]
        self.assertEqual(len(audio_events), 1)
        self.assertEqual(len(audio_events[0]["audio"]), 160000)
        self.assertEqual(closed, [])
        transport.close("user_stop")

    def test_send_large_payload_survives_slow_reader_backpressure(self):
        def script(server, ws):
            ws.send_json({"type": "session.queue_done"})
            server.received.append(ws.recv_json())
            ws.send_json({"type": "session.created", "session_id": "sess_slow", "mode": "full_duplex"})
            # Upstream reads slowly (~0.6s); the old shared 0.25s read timeout used to
            # make sendall raise "The write operation timed out" and kill the session.
            time.sleep(0.6)
            while True:
                try:
                    msg = ws.recv_json(timeout=2.0)
                except Exception:  # noqa: BLE001
                    break
                if msg is None:
                    break
                server.received.append(msg)
                if msg.get("type") == "input.append":
                    ws.send_json({"type": "response.output.delta", "kind": "listen"})
                elif msg.get("type") == "session.close":
                    break

        server = FakeRealtimeServer(script)
        server.start()
        closed = []
        transport = MiniCPMDuplexTransport("audio", self._cfg(server.port), {"system_prompt": "x"},
                                           lambda e: None, lambda kind, err: closed.append((kind, err)))
        transport.start()
        self.assertEqual(transport._ws.sock.gettimeout(), 0.0)  # non-blocking; send uses its own long deadline
        big = {"audio": "A" * 600000}
        transport.send_input(big)
        deadline = time.time() + 3
        while time.time() < deadline and not any(isinstance(m, dict) and m.get("type") == "input.append" for m in server.received):
            time.sleep(0.02)
        sent = [m for m in server.received if isinstance(m, dict) and m.get("type") == "input.append"]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["input"]["audio"], big["audio"])
        self.assertEqual(closed, [])
        transport.close("user_stop")

    def test_invalid_close_frame_is_summarised_not_dumped(self):
        def script(server, ws):
            ws.send_json({"type": "session.queue_done"})
            server.received.append(ws.recv_json())
            ws.send_json({"type": "session.created", "session_id": "sess_bad_close", "mode": "full_duplex"})
            # Reproduce the observed remote close: non-standard code 18753 + binary reason blob
            payload = struct.pack("!H", 18753) + bytes([0x0C, 0xF0, 0x00, 0x01, 0xC0, 0xEC, 0x00, 0x00, 0x30, 0xEC] * 5)
            _server_send(ws.sock, 0x8, payload)
            try:
                ws.recv_json(timeout=0.5)
            except Exception:
                pass

        server = FakeRealtimeServer(script)
        server.start()
        closed = []
        transport = MiniCPMDuplexTransport("audio", self._cfg(server.port), {"system_prompt": "x"},
                                           lambda e: None, lambda kind, err: closed.append((kind, err)))
        transport.start()
        deadline = time.time() + 2
        while time.time() < deadline and not closed:
            time.sleep(0.02)
        self.assertTrue(closed)
        kind, detail = closed[0]
        self.assertEqual(kind, "closed")
        self.assertIn("非标准关闭码 18753", detail)
        self.assertTrue("<binary" in detail or "<non-text reason" in detail)
        self.assertNotIn("DPAAA", detail)
        self.assertLess(len(detail), 160)

    def test_error_event_during_init_surfaces_message(self):
        def script(server, ws):
            ws.send_json({"type": "session.queue_done"})
            server.received.append(ws.recv_json())
            ws.send_json({"type": "error", "error": {"code": "quota", "message": "额度不足"}})
            try:
                ws.recv_json(timeout=0.2)
            except Exception:
                pass

        server = FakeRealtimeServer(script)
        server.start()
        transport = MiniCPMDuplexTransport("audio", self._cfg(server.port), {"system_prompt": "x"},
                                           lambda e: None, lambda k, e: None)
        with self.assertRaises(DuplexTransportError) as ctx:
            transport.start()
        self.assertIn("额度不足", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
