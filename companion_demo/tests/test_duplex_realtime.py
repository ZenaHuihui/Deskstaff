"""API tests for MiniCPM-o Realtime audio/video duplex sessions (mock transport)."""
from __future__ import annotations

import base64
import json
import struct
import threading
import time
import unittest
import urllib.request

from tests.chief_helpers import ChiefHarness

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"0" * 32 + b"\xff\xd9"


def pcm_chunk(samples: int = 16000) -> str:
    """1.0s of 16kHz mono float32 silence (one Omni-Flow duplex window)."""
    data = struct.pack(f"<{samples}f", *[0.0] * samples)
    return base64.b64encode(data).decode("ascii")


def wait_until(fn, timeout: float = 4.0, interval: float = 0.05):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = fn()
        if last:
            return last
        time.sleep(interval)
    raise AssertionError(f"condition not met in {timeout}s; last={last!r}")


class DuplexApiTests(unittest.TestCase):
    def setUp(self):
        self.h = ChiefHarness()

    def tearDown(self):
        self.h.close()

    def _events(self, sid: str, after: int = 0):
        code, data = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}/events?after={after}&limit=500")
        self.assertEqual(code, 200, data)
        return data

    def _create(self, body: dict):
        code, created = self.h.request("POST", "/api/chief/realtime/sessions", body)
        self.assertEqual(code, 201, created)
        return created["session"]

    def test_capabilities_and_audio_duplex_streaming(self):
        code, caps = self.h.request("GET", "/api/chief/realtime/capabilities")
        self.assertEqual(code, 200)
        self.assertTrue(caps["supported"])
        self.assertEqual(caps["modes"], ["audio", "video"])
        self.assertEqual(caps["audio_input"]["sample_rate"], 16000)
        self.assertEqual(caps["audio_output"]["sample_rate"], 24000)
        self.assertEqual(caps["transport"], "mock_duplex")

        session = self._create({
            "mode": "audio",
            "inputs": {"audio": True},
            "config": {"generate_audio": True, "tts_enabled": True, "max_slice_nums": 1},
            "duration_seconds": 30,
        })
        sid = session["id"]
        self.assertEqual(session["status"], "active")
        self.assertTrue(session["mock"])
        self.assertEqual(session["inputs"], {"audio": True, "video": False, "force_listen": False, "max_slice_nums": 1})
        self.assertEqual(session["limits"]["max_duration_seconds"], 600)
        self.assertEqual(session["limits"]["audio_input"]["sample_rate"], 16000)
        self.assertEqual(session["limits"]["audio_output"]["sample_rate"], 24000)
        data = self._events(sid)
        self.assertIn("session.created", [e["type"] for e in data["events"]])
        self.assertTrue(any(e["data"].get("mock") for e in data["events"] if e["type"] == "session.created"))

        # two audio appends: first yields listen, second yields mock text + audio
        code, r1 = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio",
                                  {"audio": pcm_chunk(), "sample_rate": 16000, "channels": 1, "dtype": "float32"})
        self.assertEqual(code, 200, r1)
        self.assertTrue(r1["accepted"])
        code, r2 = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/append",
                                  {"audio": pcm_chunk(), "max_slice_nums": 2})
        self.assertEqual(code, 200, r2)
        self.assertTrue(r2["audio_accepted"])
        events = wait_until(lambda: (lambda d: d if any(e["type"] == "output.audio" for e in d["events"]) else None)(self._events(sid)))
        types = [e["type"] for e in events["events"]]
        self.assertIn("input.sent", types)
        self.assertIn("output.listen", types)
        self.assertIn("output.text", types)
        self.assertIn("output.audio", types)
        text_events = [e for e in events["events"] if e["type"] == "output.text"]
        self.assertIn("Mock 双工", text_events[0]["data"]["text"])
        audio_events = [e for e in events["events"] if e["type"] == "output.audio"]
        audio_event = audio_events[0]["data"]
        self.assertEqual(audio_event["sample_rate"], 24000)
        self.assertEqual(audio_event["dtype"], "float32")
        self.assertEqual(audio_event["channels"], 1)
        raw = base64.b64decode(audio_event["audio"])
        self.assertEqual(len(raw) % 4, 0)
        self.assertEqual(len(raw), audio_event["bytes"])
        self.assertTrue(audio_event["mock"])

        snap = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]
        self.assertEqual(snap["stats"]["audio_chunks_in"], 2)
        self.assertEqual(snap["stats"]["appends_sent"], 2)
        self.assertEqual(snap["stats"]["video_frames_in"], 0)
        self.assertGreaterEqual(snap["stats"]["output_audio_chunks"], 1)
        self.assertIn("Mock 双工", snap["transcript"])

    def test_input_toggles_and_dropped_inputs(self):
        sid = self._create({"mode": "audio", "inputs": {"audio": True}, "duration_seconds": 30})["id"]
        # turn audio input off -> chunks are dropped with a structured reason
        code, upd = self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"audio": False})
        self.assertEqual(code, 200, upd)
        self.assertFalse(upd["session"]["inputs"]["audio"])
        code, dropped = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        self.assertEqual(code, 200)
        self.assertFalse(dropped["accepted"])
        self.assertTrue(dropped["dropped"])
        self.assertEqual(dropped["reason"], "audio_input_disabled")
        self.assertEqual(dropped["session"]["stats"]["audio_chunks_dropped"], 1)
        # video cannot be enabled in audio mode
        code, err = self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"video": True})
        self.assertEqual(code, 400)
        self.assertIn("audio 模式", err["error"]["message"])
        code, err = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/video", {"video_frames": [base64.b64encode(JPEG_BYTES).decode()]})
        self.assertEqual(code, 400)
        # unknown control field is rejected
        code, err = self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"bogus": True})
        self.assertEqual(code, 400)
        # re-enable audio + force_listen
        code, upd = self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"audio": True, "force_listen": True, "max_slice_nums": 3})
        self.assertEqual(code, 200)
        self.assertTrue(upd["session"]["inputs"]["audio"])
        self.assertTrue(upd["session"]["inputs"]["force_listen"])
        self.assertEqual(upd["session"]["config"]["max_slice_nums"], 3)
        code, ok = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        self.assertTrue(ok["accepted"])
        events = wait_until(lambda: (lambda d: d if any(e["type"] == "output.text" for e in d["events"]) else None)(self._events(sid)))
        sent = [e for e in events["events"] if e["type"] == "input.sent"]
        self.assertTrue(any(e["data"].get("force_listen") for e in sent))
        self.assertTrue(any(e["data"].get("max_slice_nums") == 3 for e in sent))

    def test_video_frames_always_ride_with_audio_and_require_audio_input(self):
        # video input cannot be created or toggled without audio (MAP full-duplex requirement)
        code, err = self.h.request("POST", "/api/chief/realtime/sessions",
                                   {"mode": "video", "inputs": {"audio": False, "video": True}})
        self.assertEqual(code, 400, err)
        self.assertIn("video 输入依赖 audio", err["error"]["message"])

        sid = self._create({"mode": "video", "inputs": {"audio": True, "video": True},
                            "duration_seconds": 30, "config": {"generate_audio": False}})["id"]
        code, err = self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"audio": False})
        self.assertEqual(code, 400, err)
        self.assertIn("video 双工需要连续音频", err["error"]["message"])
        # turning video off first allows audio off; video cannot be re-enabled while audio is off
        code, ok = self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"video": False, "audio": False})
        self.assertEqual(code, 200, ok)
        code, err = self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"video": True})
        self.assertEqual(code, 400, err)
        self.assertIn("video 输入依赖 audio", err["error"]["message"])
        self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"audio": True, "video": True})

        # frames-only upload: after ~1s the backend pads a 1s silence audio window
        # so the upstream never receives an audio-less input.append (which MAP rejects
        # with session.closed reason="backend_error").
        frame = base64.b64encode(JPEG_BYTES).decode()
        code, res = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/video",
                                   {"video_frames": [frame, frame]})
        self.assertEqual(code, 200, res)
        events = wait_until(
            lambda: (lambda d: d if any(e["type"] == "input.sent" for e in d["events"]) else None)(self._events(sid)),
            timeout=4,
        )
        sent = [e for e in events["events"] if e["type"] == "input.sent"]
        self.assertEqual(sent[0]["data"]["audio_bytes"], 64000)
        self.assertEqual(sent[0]["data"]["video_frames"], 1)
        self.assertTrue(sent[0]["data"]["silent"])
        self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"video": False})

        # force_listen without any audio must also be carried by silence audio
        code, upd = self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"force_listen": True})
        self.assertEqual(code, 200, upd)
        events = wait_until(
            lambda: (lambda d: d if any(e["type"] == "input.sent" and e["data"].get("force_listen")
                                         and not e["data"].get("video_frames") for e in d["events"]) else None)(self._events(sid)),
            timeout=4,
        )
        forced = [e for e in events["events"] if e["type"] == "input.sent" and e["data"].get("force_listen")
                  and not e["data"].get("video_frames")]
        self.assertTrue(forced)
        self.assertEqual(forced[-1]["data"]["audio_bytes"], 64000)

    def test_video_session_frames_and_combined_append(self):
        sid = self._create({
            "mode": "video", "inputs": {"audio": True, "video": True},
            "config": {"generate_audio": True, "tts_enabled": True, "max_slice_nums": 1},
            "duration_seconds": 30, "persona_id": "adou",
        })["id"]
        snap = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]
        self.assertEqual(snap["mode"], "video")
        self.assertEqual(snap["limits"]["max_duration_seconds"], 300)
        self.assertTrue(snap["inputs"]["video"])
        frame = base64.b64encode(JPEG_BYTES).decode()
        code, res = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/video", {"video_frames": [frame, frame]})
        self.assertEqual(code, 200, res)
        self.assertTrue(res["accepted"])
        self.assertEqual(res["frames_accepted"], 2)
        # combined append (audio + frame) is accepted; a second audio window yields mock output
        code, res2 = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/append",
                                    {"audio": pcm_chunk(), "video_frames": [frame], "force_listen": False})
        self.assertEqual(code, 200, res2)
        self.assertTrue(res2["audio_accepted"])
        self.assertTrue(res2["video_accepted"])
        code, res3 = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        self.assertEqual(code, 200, res3)
        events = wait_until(lambda: (lambda d: d if any(e["type"] == "output.audio" for e in d["events"]) else None)(self._events(sid)))
        self.assertTrue(any(e["type"] == "output.text" for e in events["events"]))
        # every upstream append must carry audio; only the latest frame rides per window
        sent_events = [e for e in events["events"] if e["type"] == "input.sent"]
        self.assertTrue(sent_events)
        self.assertTrue(all(e["data"]["audio_bytes"] > 0 for e in sent_events))
        self.assertEqual(sent_events[0]["data"]["video_frames"], 1)
        code, snap = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")
        self.assertEqual(snap["session"]["stats"]["video_frames_in"], 3)
        self.assertEqual(snap["session"]["stats"]["video_frames_forwarded"], 1)
        self.assertEqual(snap["session"]["stats"]["video_frames_dropped"], 2)
        self.assertEqual(snap["session"]["stats"]["audio_chunks_in"], 2)
        # disable video input -> frames dropped without error; audio continues
        self.h.request("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"video": False})
        code, dropped = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/video", {"video_frames": [frame]})
        self.assertEqual(code, 200)
        self.assertFalse(dropped["accepted"])
        self.assertEqual(dropped["reason"], "video_input_disabled")
        # 2 older frames were dropped when the window kept only the latest frame,
        # plus this rejected frame after video input was disabled.
        self.assertEqual(dropped["session"]["stats"]["video_frames_dropped"], 3)
        # combined append with video disabled accepts audio but ignores video
        code, res3 = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/append",
                                    {"audio": pcm_chunk(), "video_frames": [frame]})
        self.assertEqual(code, 200)
        self.assertTrue(res3["audio_accepted"])
        self.assertFalse(res3["video_accepted"])
        self.assertEqual(res3["dropped"]["video_frames"], 1)

    def test_validation_errors_and_close_lifecycle(self):
        for body in (
            {"mode": "chat"},
            {"mode": "audio", "inputs": {"audio": False, "video": False}},
            {"mode": "audio", "inputs": {"audio": True, "video": True}},
            {"mode": "video", "duration_seconds": 301},
            {"mode": "video", "duration_seconds": 0},
        ):
            code, err = self.h.request("POST", "/api/chief/realtime/sessions", body)
            self.assertEqual(code, 400, (body, err))

        sid = self._create({"mode": "video", "duration_seconds": 30})["id"]
        frame = base64.b64encode(JPEG_BYTES).decode()
        code, err = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/video", {"video_frames": ["not base64!!"]})
        self.assertEqual(code, 400)
        code, err = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/video",
                                   {"video_frames": [base64.b64encode(b"not a jpeg").decode()]})
        self.assertEqual(code, 400)
        code, err = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio",
                                   {"audio": base64.b64encode(b"abc").decode()})
        self.assertEqual(code, 400)  # not multiple of 4 bytes
        code, err = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio",
                                   {"audio": pcm_chunk(), "sample_rate": 8000})
        self.assertEqual(code, 400)
        code, err = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/video",
                                   {"video_frames": [frame] * 9})
        self.assertEqual(code, 400)
        code, err = self.h.request("POST", "/api/chief/realtime/sessions/rt_nope/input/audio", {"audio": pcm_chunk()})
        self.assertEqual(code, 404)

        # close -> closed event, further inputs rejected, history queryable
        code, closed = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/close", {"reason": "user_stop"})
        self.assertEqual(code, 200)
        self.assertEqual(closed["session"]["status"], "closed")
        self.assertEqual(closed["session"]["close_reason"], "user_stop")
        events = self._events(sid)
        self.assertEqual(events["events"][-1]["type"], "closed")
        code, err = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        self.assertEqual(code, 400)
        code, sessions = self.h.request("GET", "/api/chief/realtime/sessions")
        self.assertIn(sid, [s["id"] for s in sessions["sessions"]])

    def test_small_audio_chunks_are_batched_into_one_second_windows(self):
        sid = self._create({"mode": "audio", "duration_seconds": 30})["id"]
        # 10 × 100ms chunks (like a 100ms mic timer) must become ONE 1s upstream append,
        # not 10 model steps (which exhausted the remote step budget after ~6.6s in practice).
        for _ in range(10):
            code, res = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk(1600)})
            self.assertEqual(code, 200, res)
            self.assertTrue(res["accepted"])
        wait_until(lambda: self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]["stats"]["appends_sent"] >= 1)
        snap = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]
        self.assertEqual(snap["stats"]["audio_chunks_in"], 10)
        self.assertEqual(snap["stats"]["appends_sent"], 1)
        self.assertEqual(snap["stats"]["audio_bytes_forwarded"], 64000)
        events = self._events(sid)
        sent = [e for e in events["events"] if e["type"] == "input.sent"]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["data"]["audio_bytes"], 64000)

    def test_upstream_drop_auto_reconnects_and_continues(self):
        sid = self._create({"mode": "audio", "duration_seconds": 30})["id"]
        self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        live = self.h.chief._realtime_sessions[sid]
        old_remote = live.remote_session_id
        # simulate an unexpected upstream close while the session is live
        self.h.chief._on_duplex_closed(live, "closed", "simulated upstream drop")
        self.assertEqual(live.status, "reconnecting")
        events = wait_until(lambda: (lambda d: d if any(e["type"] == "session.recreated" for e in d["events"]) else None)(self._events(sid)), timeout=5)
        types = [e["type"] for e in events["events"]]
        self.assertIn("reconnecting", types)
        self.assertIn("session.recreated", types)
        snap = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]
        self.assertEqual(snap["status"], "active")
        self.assertEqual(snap["error"], "")
        self.assertEqual(snap["reconnect_attempts"], 0)
        self.assertNotEqual(snap["remote_session_id"], old_remote)
        # input during/after reconnect keeps working without closing the local session
        code, more = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        self.assertEqual(code, 200, more)
        self.assertTrue(more["accepted"])
        final = self._events(sid)
        self.assertNotIn("closed", [e["type"] for e in final["events"]])

    def test_remote_close_without_reconnect_is_not_an_error(self):
        sid = self._create({"mode": "audio", "duration_seconds": 30})["id"]
        live = self.h.chief._realtime_sessions[sid]
        live.max_reconnect_attempts = 0
        self.h.chief._on_duplex_closed(live, "closed", "WebSocket 已关闭（远端关闭，非标准关闭码 18753，<non-text reason 47 bytes>）")
        snap = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]
        self.assertEqual(snap["status"], "closed")
        self.assertEqual(snap["error"], "")
        self.assertEqual(snap["close_reason"], "remote_closed")
        self.assertIn("非标准关闭码 18753", snap["close_detail"])
        events = self._events(sid)
        closed_events = [e for e in events["events"] if e["type"] == "closed"]
        self.assertEqual(closed_events[-1]["data"]["error"], "")
        self.assertNotIn("error", [e["type"] for e in events["events"]])

    def test_duration_limit_auto_continues_without_closing(self):
        sid = self._create({"mode": "audio", "duration_seconds": 1, "auto_continue": True})["id"]
        live = self.h.chief._realtime_sessions[sid]
        old_remote = live.remote_session_id
        events = wait_until(
            lambda: (lambda d: d if any(e["type"] == "session.recreated" and e["data"].get("rotated") for e in d["events"]) else None)(self._events(sid)),
            timeout=6,
        )
        types = [e["type"] for e in events["events"]]
        self.assertIn("reconnecting", types)
        self.assertNotIn("closed", types)
        snap = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]
        self.assertEqual(snap["status"], "active")
        self.assertTrue(snap["auto_continue"])
        self.assertGreaterEqual(snap["rotation_count"], 1)
        self.assertNotEqual(snap["remote_session_id"], old_remote)
        code, more = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        self.assertEqual(code, 200, more)
        self.assertTrue(more["accepted"])

    def test_duration_limit_closes_when_auto_continue_disabled(self):
        sid = self._create({"mode": "audio", "duration_seconds": 1, "auto_continue": False})["id"]
        wait_until(lambda: self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]["status"] == "closed", timeout=6)
        snap = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]
        self.assertEqual(snap["status"], "closed")
        self.assertEqual(snap["close_reason"], "duration_limit")
        self.assertFalse(snap["auto_continue"])

    def test_send_failure_uses_reconnect_instead_of_finalizing(self):
        sid = self._create({"mode": "audio", "duration_seconds": 30})["id"]
        live = self.h.chief._realtime_sessions[sid]
        old_remote = live.remote_session_id
        calls = {"n": 0}

        def flaky_send(payload):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("The write operation timed out")

        live.transport.send_input = flaky_send
        code, res = self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        self.assertEqual(code, 200, res)
        events = wait_until(
            lambda: (lambda d: d if any(e["type"] == "session.recreated" for e in d["events"]) else None)(self._events(sid)),
            timeout=5,
        )
        self.assertIn("reconnecting", [e["type"] for e in events["events"]])
        self.assertNotIn("closed", [e["type"] for e in events["events"]])
        snap = self.h.request("GET", f"/api/chief/realtime/sessions/{sid}")[1]["session"]
        self.assertEqual(snap["status"], "active")
        self.assertEqual(snap["error"], "")
        self.assertNotEqual(snap["remote_session_id"], old_remote)

    def test_session_sse_stream_delivers_created_output_and_closed(self):
        sid = self._create({"mode": "audio", "duration_seconds": 30})["id"]
        received: list[dict] = []
        error: list[str] = []

        def reader():
            try:
                with urllib.request.urlopen(f"{self.h.base}/api/chief/realtime/sessions/{sid}/stream?after=0", timeout=6) as resp:
                    for raw in resp:
                        line = raw.decode("utf-8", errors="replace").strip()
                        if line.startswith("data:"):
                            received.append(json.loads(line[5:].strip()))
            except Exception as exc:  # noqa: BLE001
                error.append(str(exc))

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm_chunk()})
        wait_until(lambda: any(e["type"] == "output.text" for e in received))
        self.h.request("POST", f"/api/chief/realtime/sessions/{sid}/close", {"reason": "done"})
        thread.join(timeout=5)
        self.assertEqual(error, [])
        types = [e["type"] for e in received]
        self.assertIn("session.created", types)
        self.assertIn("output.text", types)
        self.assertEqual(types[-1], "closed")


if __name__ == "__main__":
    unittest.main()
