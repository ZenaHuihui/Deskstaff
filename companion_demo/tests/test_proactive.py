"""Tests for the proactive behavior detection lab (scenarios, verdicts, API)."""
from __future__ import annotations

import base64
import json
import math
import struct
import tempfile
import time
import unittest
from pathlib import Path

from companion.chief_proactive import (
    canon_action,
    canon_behavior,
    evaluate_detection,
    extract_json_object,
    normalize_detection,
)
from companion.proactive_scenarios import SCENARIOS

from tests.chief_helpers import ChiefHarness

try:
    from fastapi.testclient import TestClient
    from companion.api.app import create_app

    HAS_FASTAPI = True
except Exception:  # noqa: BLE001 - optional dependencies
    TestClient = None
    HAS_FASTAPI = False


def _scenario(scenario_id):
    return next(item for item in SCENARIOS if item["id"] == scenario_id)


def _checkpoint(scenario_id, checkpoint_id):
    return next(cp for cp in _scenario(scenario_id)["checkpoints"] if cp["id"] == checkpoint_id)


def _silence_b64(seconds=1.0):
    count = int(16000 * seconds)
    return base64.b64encode(struct.pack(f"<{count}f", *([0.0] * count))).decode()


def _voice_b64(seconds=1.0, amplitude=0.05):
    count = int(16000 * seconds)
    samples = [amplitude * math.sin(2 * math.pi * 440 * i / 16000) for i in range(count)]
    return base64.b64encode(struct.pack(f"<{count}f", *samples)).decode()


TEST_JPEG_B64 = base64.b64encode(b"\xff\xd8\xff\xe0" + b"proactive-live-test-frame").decode()


class ProactiveScenarioCatalogTests(unittest.TestCase):
    def test_catalog_covers_five_acts_and_six_checkpoints(self):
        self.assertEqual([item["act"] for item in SCENARIOS], [1, 2, 3, 4, 5])
        self.assertEqual(len(SCENARIOS), 5)
        self.assertEqual(sum(len(item["checkpoints"]) for item in SCENARIOS), 6)
        for scenario in SCENARIOS:
            self.assertTrue(scenario["frames"])
            self.assertTrue(scenario["checkpoints"])
            for frame in scenario["frames"]:
                self.assertTrue(frame.get("cue"), f"missing acting cue: {scenario['id']} {frame.get('kind')}")
            for cp in scenario["checkpoints"]:
                self.assertTrue(0 <= cp["frame_index"] < len(scenario["frames"]))
        act3 = _scenario("act3_screen_stall")
        self.assertEqual([cp["expected"]["detected"] for cp in act3["checkpoints"]], [False, True])

    def test_script_quotes_and_redaction_placeholders_are_preserved(self):
        act1 = _scenario("act1_presence_wake")
        self.assertIn("第 6–7 页对比维度", act1["script_line"])
        self.assertIn("（813 224）", act1["script_line"])
        act2 = _scenario("act2_barge_in_coffee")
        self.assertIn("等等，我现在还不想干，先点一杯咖啡吧。", act2["script_line"])
        self.assertIn("好的哥们，前几天都喝的瑞幸，今天可以考虑换换口味。", act2["script_line"])
        act3 = _scenario("act3_screen_stall")
        self.assertIn("停了 7 分钟没动，这一页 PPT 有什么困难吗？", act3["script_line"])
        act4 = _scenario("act4_deictic_redaction")
        self.assertIn("这块太硬了，领导估计看不懂。", act4["script_line"])
        self.assertIn("端侧量化与并发调度", act4["story"])
        for token in ("⟨DOC_1⟩", "⟨ORG_1⟩", "⟨AMOUNT_1⟩"):
            self.assertIn(token, act4["script_line"])
        act5 = _scenario("act5_leave_sleep")
        self.assertIn("咖啡偏好偶有变化，不再默认只推瑞幸", act5["script_line"])
        self.assertIn("向领导汇报优先『结论 + 业务价值』版本", act5["script_line"])


class ProactiveVerdictTests(unittest.TestCase):
    def test_extract_json_handles_fences_and_prefix_text(self):
        obj, err = extract_json_object('```json\n{"detected": true}\n```')
        self.assertEqual(err, "")
        self.assertEqual(obj, {"detected": True})
        obj, err = extract_json_object('结果如下：{"detected": false, "behavior": "no_action"}')
        self.assertEqual(err, "")
        self.assertFalse(obj["detected"])
        obj, err = extract_json_object("not json")
        self.assertIsNone(obj)
        self.assertTrue(err)

    def test_alias_normalisation(self):
        self.assertEqual(canon_behavior("Presence Enter"), "user_present")
        self.assertEqual(canon_behavior("interrupted_by_user"), "barge_in")
        self.assertEqual(canon_behavior("deictic"), "deictic_reference")
        self.assertEqual(canon_action("stop and reply"), "barge_in_reply")
        self.assertEqual(canon_action("cloud_polish"), "cloud_rewrite")
        self.assertEqual(canon_action("stay silent"), "listen")

    def test_mismatched_answer_fails_core_checks_only(self):
        scenario = _scenario("act3_screen_stall")
        checkpoint = _checkpoint("act3_screen_stall", "cp2_speak_at_7min")
        parsed = normalize_detection({
            "detected": True, "behavior": "user_present", "confidence": 0.4,
            "proactive": False, "action": "listen", "evidence": [],
            "utterance": "早上好", "reason": "test",
        })
        verdict = evaluate_detection(scenario, checkpoint, parsed)
        self.assertFalse(verdict["passed"])
        failed = {item["name"] for item in verdict["checks"] if not item["ok"]}
        self.assertEqual(failed, {"behavior", "action", "proactive"})
        advisory_failed = {item["name"] for item in verdict["advisories"] if not item["ok"]}
        self.assertTrue({"confidence", "evidence", "utterance"} <= advisory_failed)
        self.assertLess(verdict["score"], 1.0)
        self.assertGreater(verdict["score"], 0.0)

    def test_invalid_json_fails_only_the_parse_check(self):
        verdict = evaluate_detection(
            _scenario("act1_presence_wake"),
            _checkpoint("act1_presence_wake", "cp1_wake_and_brief"),
            None, "bad",
        )
        self.assertFalse(verdict["passed"])
        self.assertEqual(len(verdict["checks"]), 1)
        self.assertEqual(verdict["checks"][0]["name"], "json_parse")
        self.assertEqual(verdict["advisories"], [])

    def test_content_hints_are_advisory_and_do_not_block_trigger(self):
        # The model triggered the right behaviour and action with different
        # wording and without spelling out redaction steps / evidence details:
        # the scenario counts as triggered; content hints are only advisory.
        scenario = _scenario("act4_deictic_redaction")
        checkpoint = _checkpoint("act4_deictic_redaction", "cp1_resolve_and_redact")
        parsed = normalize_detection({
            "detected": True, "behavior": "deictic_reference", "confidence": 0.9,
            "proactive": False, "action": "cloud_rewrite",
            "evidence": [], "resolved_reference": "第 7 页",
            "plan_steps": ["plan: 直接改写"], "utterance": "这段话可以更口语一点。", "reason": "x",
        })
        verdict = evaluate_detection(scenario, checkpoint, parsed)
        self.assertTrue(verdict["passed"], verdict["checks"])
        self.assertEqual(verdict["score"], 1.0)
        advisory_failed = {item["name"] for item in verdict["advisories"] if not item["ok"]}
        self.assertTrue({"evidence", "resolved_reference", "plan", "utterance"} <= advisory_failed)


class ProactiveServiceApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = ChiefHarness("chief.mock.json")

    @classmethod
    def tearDownClass(cls):
        cls.harness.close()

    def test_capabilities_and_scenarios(self):
        code, cap = self.harness.request("GET", "/api/chief/proactive/capabilities")
        self.assertEqual(code, 200, cap)
        self.assertEqual(cap["protocol"], "chief.proactive-eval/v1")
        self.assertEqual(cap["scenario_count"], 5)
        self.assertEqual(cap["checkpoint_count"], 6)
        code, data = self.harness.request("GET", "/api/chief/proactive/scenarios")
        self.assertEqual(code, 200)
        self.assertEqual(len(data["scenarios"]), 5)
        self.assertEqual(data["behaviors"][0]["code"], "user_present")
        code, contract = self.harness.request("GET", "/api/chief/client-contract")
        self.assertEqual(code, 200)
        self.assertTrue(any(ep["path"] == "/api/chief/proactive/evaluate" for ep in contract["endpoints"]))

    def test_run_scenario_passes_all_checkpoints_with_mock_model(self):
        for scenario in SCENARIOS:
            code, result = self.harness.request("POST", "/api/chief/proactive/run", {"scenario_id": scenario["id"]})
            self.assertEqual(code, 200, result)
            failed = [item for item in result["results"] if not item["passed"]]
            self.assertTrue(result["summary"]["all_passed"], [(item["checkpoint_id"], item["checks"]) for item in failed])
            self.assertEqual(result["summary"]["total"], len(scenario["checkpoints"]))
            for item in result["results"]:
                self.assertEqual(item["status"], "ok")
                self.assertTrue(item["checks"])
                self.assertIn("prompt", item)

    def test_evaluate_single_checkpoint_and_history(self):
        code, result = self.harness.request("POST", "/api/chief/proactive/evaluate", {
            "scenario_id": "act3_screen_stall", "checkpoint_id": "cp1_quiet_before_threshold",
            "persona_id": "linyan",
        })
        self.assertEqual(code, 200, result)
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual(result["parsed"]["action"], "listen")
        self.assertFalse(result["parsed"]["detected"])
        code, detail = self.harness.request("GET", f"/api/chief/proactive/runs/{result['run_id']}")
        self.assertEqual(code, 200)
        self.assertEqual(detail["run"]["run_id"], result["run_id"])
        code, listing = self.harness.request("GET", "/api/chief/proactive/runs?scenario_id=act3_screen_stall")
        self.assertEqual(code, 200)
        self.assertTrue(any(row["run_id"] == result["run_id"] for row in listing["runs"]))
        self.assertIn("stats", listing)

    def test_prompt_sent_to_model_excludes_expected_answer(self):
        code, result = self.harness.request("POST", "/api/chief/proactive/evaluate", {
            "scenario_id": "act4_deictic_redaction", "checkpoint_id": "cp1_resolve_and_redact",
        })
        self.assertEqual(code, 200, result)
        user_prompt = result["prompt"]["user"]
        self.assertIn("这块太硬了", user_prompt)
        self.assertIn("端侧量化与并发调度", user_prompt)
        self.assertNotIn("script_expectation", user_prompt)
        self.assertNotIn("结论价值版：零额外硬件投入", user_prompt)
        self.assertNotIn("行为码匹配", user_prompt)
        self.assertNotIn("演绎动作", user_prompt)
        self.assertEqual(result["parsed"]["action"], "cloud_rewrite")
        self.assertTrue(result["passed"], result["checks"])
        self.assertTrue(result["advisories"])

    def test_images_are_forwarded_and_cues_stay_ui_only(self):
        cam = "data:image/jpeg;base64," + "A" * 200
        scr = "data:image/jpeg;base64," + "B" * 200
        code, result = self.harness.request("POST", "/api/chief/proactive/evaluate", {
            "scenario_id": "act4_deictic_redaction",
            "images": [{"source": "camera", "data": cam}, {"source": "screen", "data": scr}],
        })
        self.assertEqual(code, 200, result)
        self.assertTrue(result["passed"], result["checks"])
        self.assertTrue(result["image_attached"])
        self.assertEqual(result["image_sources"], ["camera", "screen"])
        self.assertEqual(result["image_count"], 2)
        prompt = result["prompt"]["user"]
        self.assertIn("[实拍画面]", prompt)
        self.assertIn("摄像头实时帧", prompt)
        self.assertIn("屏幕共享帧", prompt)
        self.assertNotIn("演绎动作", prompt)
        # legacy single image still works
        code, single = self.harness.request("POST", "/api/chief/proactive/evaluate", {
            "scenario_id": "act1_presence_wake", "image": cam,
        })
        self.assertEqual(code, 200, single)
        self.assertEqual(single["image_sources"], ["image"])
        # too many / bad source / both fields -> 400
        code, _ = self.harness.request("POST", "/api/chief/proactive/evaluate", {
            "scenario_id": "act1_presence_wake", "images": [cam, cam, cam],
        })
        self.assertEqual(code, 400)
        code, _ = self.harness.request("POST", "/api/chief/proactive/evaluate", {
            "scenario_id": "act1_presence_wake", "images": [{"source": "mic", "data": cam}],
        })
        self.assertEqual(code, 400)
        code, _ = self.harness.request("POST", "/api/chief/proactive/evaluate", {
            "scenario_id": "act1_presence_wake", "image": cam, "images": [cam],
        })
        self.assertEqual(code, 400)

    def test_validation_and_not_found(self):
        code, body = self.harness.request("POST", "/api/chief/proactive/evaluate", {"scenario_id": "nope"})
        self.assertEqual(code, 404)
        self.assertEqual(body["error"]["code"], "not_found")
        code, body = self.harness.request("POST", "/api/chief/proactive/evaluate", {
            "scenario_id": "act1_presence_wake", "persona_id": "ghost",
        })
        self.assertEqual(code, 400)
        code, body = self.harness.request("POST", "/api/chief/proactive/evaluate", {
            "scenario_id": "act1_presence_wake", "image": "http://x/y.png",
        })
        self.assertEqual(code, 400)
        code, body = self.harness.request("GET", "/api/chief/proactive/runs/pro_missing")
        self.assertEqual(code, 404)

    def test_console_page_exposes_proactive_tab(self):
        code, html = self.harness.request("GET", "/chief")
        self.assertEqual(code, 200)
        self.assertIn('data-tab="proactive"', html)
        self.assertIn('id="view-proactive"', html)
        self.assertIn('id="pro-live-start"', html)
        self.assertIn('id="pro-live-stop"', html)
        self.assertIn('id="pro-live-eval"', html)
        self.assertIn('id="pro-live-cam"', html)
        self.assertIn('id="pro-live-screen-btn"', html)
        self.assertIn('id="pro-live-camera"', html)
        self.assertIn('id="pro-live-still"', html)
        self.assertIn('id="pro-live-wait"', html)
        self.assertIn('id="pro-live-quiet"', html)
        self.assertIn('id="pro-cue"', html)
        self.assertIn('id="pro-live-timeline"', html)
        self.assertIn('id="pro-audio-toggle"', html)
        code, js = self.harness.request("GET", "/assets/chief-proactive.js")
        self.assertEqual(code, 200)
        self.assertIn("ChiefProactive", js)
        self.assertIn("getUserMedia", js)
        self.assertIn("getDisplayMedia", js)
        self.assertIn("/api/chief/proactive/live/", js)
        self.assertIn("/input/append", js)
        self.assertIn("float32ToB64", js)
        self.assertIn("pollDuplexAudio", js)
        self.assertIn("output.audio", js)
        self.assertIn("/cue", js)
        self.assertIn("双工模型自身输出", js)
        # Single voice: the duplex model speaks for itself; no browser TTS second voice.
        self.assertNotIn("speechSynthesis", js)
        self.assertNotIn("▶ 播报这句", js)


@unittest.skipUnless(HAS_FASTAPI, "FastAPI dependencies are not installed")
class ProactiveFastApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from companion.config import PROJECT_ROOT, deep_merge, load_config

        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        config = load_config(PROJECT_ROOT / "config" / "chief.mock.json")
        config = deep_merge(config, {
            "agent": {"mock_initial_delay_ms": 0, "mock_chunk_delay_ms": 0},
            "chief": {
                "data_dir": str(Path(cls.tmp.name) / "artifacts"),
                "persona_dir": str(Path(cls.tmp.name) / "personas"),
                "demo_agent_enabled": False,
            },
        })
        db_path = Path(cls.tmp.name) / "chief.db"
        config["storage"]["db_path"] = str(db_path)
        cls.app = create_app(config, db_path=db_path, port=8798)
        cls.client_cm = TestClient(cls.app)
        cls.client = cls.client_cm.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_cm.__exit__(None, None, None)
        cls.tmp.cleanup()

    def test_fastapi_proactive_routes(self):
        cap = self.client.get("/api/chief/proactive/capabilities")
        self.assertEqual(cap.status_code, 200)
        evaluated = self.client.post("/api/chief/proactive/evaluate",
                                     json={"scenario_id": "act2_barge_in_coffee"})
        self.assertEqual(evaluated.status_code, 200, evaluated.text)
        self.assertTrue(evaluated.json()["passed"], evaluated.json()["checks"])
        ran = self.client.post("/api/chief/proactive/run", json={"scenario_id": "act5_leave_sleep"})
        self.assertEqual(ran.status_code, 200, ran.text)
        self.assertTrue(ran.json()["summary"]["all_passed"])
        spec = self.client.get("/openapi.json").json()
        self.assertIn("/api/chief/proactive/evaluate", spec["paths"])
        page = self.client.get("/chief/proactive")
        self.assertEqual(page.status_code, 200)
        self.assertIn('id="view-proactive"', page.text)
        live = self.client.get("/openapi.json").json()
        self.assertIn("/api/chief/proactive/live/{session_id}", live["paths"])
        self.assertIn("/api/chief/proactive/live/{session_id}/evaluate", live["paths"])

    def test_fastapi_live_duplex_proactive(self):
        created = self.client.post("/api/chief/realtime/sessions", json={
            "mode": "video", "persona_id": "linyan", "inputs": {"audio": True, "video": True},
            "config": {"generate_audio": True, "tts_enabled": True},
            "duration_seconds": 60, "auto_continue": True,
            "proactive": {"scenario_id": "act1_presence_wake", "auto": True,
                          "wait_timeout_seconds": 3, "quiet_window_seconds": 2},
        })
        self.assertEqual(created.status_code, 201, created.text)
        sid = created.json()["session"]["id"]
        try:
            live = self.app.state.services.chief._get_live_realtime(sid)
            self.assertIn("[实时双工主动行为模式]", live.init_payload["system_prompt"])
            self.assertIn("用户直接说话", live.init_payload["system_prompt"])
            for _ in range(2):
                pushed = self.client.post(f"/api/chief/realtime/sessions/{sid}/input/append", json={
                    "audio": _silence_b64(), "video_frames": [TEST_JPEG_B64]})
                self.assertEqual(pushed.status_code, 200, pushed.text)
                time.sleep(0.25)
            deadline = time.time() + 5
            state = None
            while time.time() < deadline:
                state = self.client.get(f"/api/chief/proactive/live/{sid}").json()
                if any((item.get("parsed") or {}).get("behavior") == "user_present"
                       for item in state["watcher"].get("results") or []):
                    break
                time.sleep(0.1)
            results = state["watcher"].get("results") or []
            hit = [item for item in results if (item.get("parsed") or {}).get("behavior") == "user_present"]
            self.assertTrue(hit, results)
            self.assertTrue(hit[-1]["observer"])
            self.assertTrue(hit[-1]["passed"], hit[-1]["checks"])
            cue = self.client.post(f"/api/chief/proactive/live/{sid}/cue", json={})
            self.assertEqual(cue.status_code, 200, cue.text)
            self.assertIn("pending", cue.json())
            stopped = self.client.post(f"/api/chief/proactive/live/{sid}/stop", json={})
            self.assertEqual(stopped.status_code, 200)
        finally:
            self.client.post(f"/api/chief/realtime/sessions/{sid}/close", json={"reason": "test_done"})


class ProactiveObserverLogicTests(unittest.TestCase):
    """Deterministic observer state-machine tests (duplex model output only; no extra model call)."""

    class FakeSession:
        def __init__(self, sid):
            self.id = sid
            self.mode = "video"
            self.transport_kind = "mock_duplex"
            self.persona_id = "linyan"
            self.events = []

        def snapshot(self, include_transcript=True):
            return {"id": self.id, "status": "active"}

        def publish(self, type_, data=None):
            self.events.append((type_, data))
            return {"type": type_, "data": data}

    @classmethod
    def setUpClass(cls):
        cls.harness = ChiefHarness("chief.mock.json")
        cls.chief = cls.harness.chief

    @classmethod
    def tearDownClass(cls):
        cls.harness.close()

    def _state(self, scenario_id, *, auto=True, threshold=420.0, wait=12.0, quiet=6.0):
        sid = f"fake_{scenario_id}_{time.time_ns()}"
        session = self.FakeSession(sid)
        state = self.chief._ensure_live_state(sid)
        state.scenario_id = scenario_id
        state.persona_id = "linyan"
        state.auto = auto
        state.still_threshold_seconds = threshold
        state.wait_timeout_seconds = wait
        state.quiet_window_seconds = quiet
        return session, state

    @staticmethod
    def _scenario(scenario_id):
        return next(item for item in SCENARIOS if item["id"] == scenario_id)

    def test_duplex_prompt_contains_priority_and_scenario_rules(self):
        prompt = self.chief._build_proactive_duplex_prompt("act3_screen_stall", 420)
        self.assertIn("[实时双工主动行为模式]", prompt)
        self.assertIn("用户直接说话、提问或插话时永远优先", prompt)
        self.assertIn("420 秒", prompt)
        self.assertIn("7 分钟", prompt)
        generic = self.chief._build_proactive_duplex_prompt("", None)
        self.assertIn("[实时双工主动行为模式]", generic)
        self.assertIn("用户离开镜头", generic)

    def test_proactive_speech_is_detected_from_duplex_model_output(self):
        session, state = self._state("act1_presence_wake")
        now = time.monotonic()
        self.chief._observer_on_burst_start(session, state, now)
        result = state.results[-1]
        self.assertTrue(result["observer"])
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual(result["parsed"]["behavior"], "user_present")
        self.assertEqual(result["parsed"]["action"], "speak")
        self.assertEqual(result["trigger"], "proactive_speech")
        self.assertEqual(result["model"]["voice"], "duplex_output.audio")
        self.assertTrue(any(kind == "proactive.detected" for kind, _ in session.events))

    def test_early_proactive_speech_fails_quiet_gate(self):
        session, state = self._state("act3_screen_stall", threshold=420.0)
        now = time.monotonic()
        self.chief._observer_on_burst_start(session, state, now)
        result = state.results[-1]
        self.assertFalse(result["passed"])
        self.assertEqual(result["parsed"]["behavior"], "screen_stall")
        self.assertEqual(result["trigger"], "proactive_speech")

    def test_quiet_gate_passes_after_window_without_speech(self):
        scenario = self._scenario("act3_screen_stall")
        session, state = self._state("act3_screen_stall", threshold=420.0, quiet=5.0)
        now = time.monotonic()
        self.chief._start_check(session, state, now, scenario=scenario,
                                checkpoint=scenario["checkpoints"][0], trigger="manual_cue", force=True)
        self.assertEqual(state.pending_check["expect"], "quiet")
        self.chief._observer_tick(session, state, now + 1.0)
        self.assertIsNotNone(state.pending_check)
        self.chief._observer_tick(session, state, now + 6.0)
        result = state.results[-1]
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual(result["trigger"], "quiet_observed")
        self.assertEqual(result["parsed"]["action"], "listen")
        self.assertIsNone(state.pending_check)

    def test_threshold_proactive_speech_passes(self):
        scenario = self._scenario("act3_screen_stall")
        session, state = self._state("act3_screen_stall", threshold=420.0, wait=10.0)
        now = time.monotonic()
        state.frames_seen = 3
        state.still_since = now - 500
        state.still_fired = {60, 420}
        self.chief._start_check(session, state, now, scenario=scenario,
                                checkpoint=scenario["checkpoints"][1], trigger="still_threshold", force=True)
        self.assertEqual(state.pending_check["expect"], "speak")
        state.burst_user_spoke = False
        self.chief._observer_on_burst_start(session, state, now + 1.0)
        result = state.results[-1]
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual(result["parsed"]["action"], "speak")
        self.assertEqual(result["trigger"], "still_threshold")

    def test_speak_timeout_fails_when_model_stays_silent(self):
        scenario = self._scenario("act1_presence_wake")
        session, state = self._state("act1_presence_wake", wait=3.0)
        now = time.monotonic()
        self.chief._start_check(session, state, now, scenario=scenario,
                                checkpoint=scenario["checkpoints"][0], trigger="manual_cue", force=True)
        self.chief._observer_tick(session, state, now + 4.0)
        result = state.results[-1]
        self.assertFalse(result["passed"])
        self.assertEqual(result["parsed"]["action"], "listen")
        self.assertEqual(result["trigger"], "manual_cue")

    def test_user_speech_has_priority_and_barge_in_reply_passes(self):
        session, state = self._state("act2_barge_in_coffee", wait=5.0)
        now = time.monotonic()
        state.last_voiced_onset_at = now
        self.chief._observer_on_user_speech(session, state, now, True)
        self.assertEqual(state.pending_check["expect"], "reply")
        self.assertEqual(state.pending_check["trigger"], "barge_in")
        state.burst_user_spoke = True
        self.chief._observer_on_burst_start(session, state, now + 0.5)
        result = state.results[-1]
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual(result["parsed"]["behavior"], "barge_in")
        self.assertEqual(result["parsed"]["action"], "barge_in_reply")
        self.assertEqual(result["trigger"], "barge_in")

    def test_user_initiated_burst_does_not_satisfy_proactive_speak(self):
        scenario = self._scenario("act1_presence_wake")
        session, state = self._state("act1_presence_wake", wait=4.0)
        now = time.monotonic()
        self.chief._start_check(session, state, now, scenario=scenario,
                                checkpoint=scenario["checkpoints"][0], trigger="manual_cue", force=True)
        state.burst_user_spoke = True  # replying to the user: priority interaction, not proactive detection
        self.chief._observer_on_burst_start(session, state, now + 0.5)
        self.assertIsNotNone(state.pending_check)
        self.assertFalse(state.results)
        self.chief._observer_tick(session, state, now + 5.0)
        self.assertFalse(state.results[-1]["passed"])

    def test_reply_timeout_fails(self):
        session, state = self._state("act2_barge_in_coffee", wait=3.0)
        now = time.monotonic()
        state.last_voiced_onset_at = now
        self.chief._observer_on_user_speech(session, state, now, False)
        self.assertEqual(state.pending_check["trigger"], "user_speech")
        self.chief._observer_tick(session, state, now + 4.0)
        result = state.results[-1]
        self.assertFalse(result["passed"])
        self.assertEqual(result["parsed"]["action"], "listen")

    def test_sleep_scenario_passes_when_model_stays_silent(self):
        scenario = self._scenario("act5_leave_sleep")
        session, state = self._state("act5_leave_sleep", quiet=4.0)
        now = time.monotonic()
        self.chief._start_check(session, state, now, scenario=scenario,
                                checkpoint=scenario["checkpoints"][0], trigger="manual_cue", force=True)
        self.assertEqual(state.pending_check["expect"], "sleep")
        self.chief._observer_tick(session, state, now + 5.0)
        result = state.results[-1]
        self.assertTrue(result["passed"], result["checks"])
        self.assertEqual(result["parsed"]["behavior"], "user_absent")
        self.assertEqual(result["parsed"]["action"], "sleep")


class ProactiveLiveDuplexTests(unittest.TestCase):
    """HTTP-level live duplex observer tests with the mock duplex transport."""

    @classmethod
    def setUpClass(cls):
        cls.harness = ChiefHarness("chief.mock.json")

    @classmethod
    def tearDownClass(cls):
        cls.harness.close()

    def _create_session(self, mode="video", proactive=None):
        body = {
            "mode": mode, "persona_id": "linyan",
            "inputs": {"audio": True, "video": mode == "video"},
            "config": {"generate_audio": True, "tts_enabled": True, "max_slice_nums": 1},
            "duration_seconds": 120, "auto_continue": True,
        }
        if proactive is not None:
            body["proactive"] = proactive
        code, data = self.harness.request("POST", "/api/chief/realtime/sessions", body)
        self.assertEqual(code, 201, data)
        return data["session"]["id"]

    def _close(self, sid):
        try:
            self.harness.request("POST", f"/api/chief/realtime/sessions/{sid}/close", {"reason": "test_done"})
        except Exception:  # noqa: BLE001
            pass

    def _live(self, sid):
        code, data = self.harness.request("GET", f"/api/chief/proactive/live/{sid}")
        self.assertEqual(code, 200, data)
        return data

    def _wait(self, sid, predicate, timeout=6.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            last = self._live(sid)
            if predicate(last):
                return last
            time.sleep(0.08)
        self.fail(f"live condition not met in {timeout}s; watcher={last and last.get('watcher')}")

    def _push(self, sid, audio_b64, frames=None):
        body = {"audio": audio_b64}
        if frames:
            body["video_frames"] = frames
        code, data = self.harness.request("POST", f"/api/chief/realtime/sessions/{sid}/input/append", body)
        self.assertEqual(code, 200, data)
        self.assertTrue(data.get("audio_accepted"), data)

    def test_duplex_prompt_injected_and_observer_auto_detects_proactive_speech(self):
        sid = self._create_session("video", {
            "scenario_id": "act1_presence_wake", "auto": True,
            "still_threshold_seconds": 420, "wait_timeout_seconds": 3, "quiet_window_seconds": 2,
        })
        try:
            live = self.harness.chief._get_live_realtime(sid)
            self.assertIn("[实时双工主动行为模式]", live.init_payload["system_prompt"])
            self.assertIn("用户直接说话", live.init_payload["system_prompt"])
            self._push(sid, _silence_b64(), [TEST_JPEG_B64])
            self._wait(sid, lambda d: d["watcher"]["signals"]["windows"] >= 1, timeout=4)
            time.sleep(0.25)
            self._push(sid, _silence_b64(), [TEST_JPEG_B64])
            state = self._wait(sid, lambda d: any(
                (item.get("parsed") or {}).get("behavior") == "user_present"
                for item in d["watcher"].get("results") or []), timeout=5)
            hit = [item for item in state["watcher"]["results"]
                   if (item.get("parsed") or {}).get("behavior") == "user_present"][-1]
            self.assertTrue(hit["observer"])
            self.assertEqual(hit["source"], "duplex_model_output")
            self.assertEqual(hit["trigger"], "proactive_speech")
            self.assertTrue(hit["passed"], hit["checks"])
            self.assertIn("Mock", hit["parsed"]["utterance"])
            self.assertEqual(hit["model"]["voice"], "duplex_output.audio")
        finally:
            self._close(sid)

    def test_manual_cue_waits_for_duplex_model_speech(self):
        sid = self._create_session("video", {
            "scenario_id": "act1_presence_wake", "auto": False,
            "wait_timeout_seconds": 4, "quiet_window_seconds": 2,
        })
        try:
            self._push(sid, _silence_b64(), [TEST_JPEG_B64])
            self._wait(sid, lambda d: d["watcher"]["signals"]["windows"] >= 1, timeout=4)
            time.sleep(0.3)
            self._push(sid, _silence_b64(), [TEST_JPEG_B64])
            self._wait(sid, lambda d: d["watcher"]["signals"]["windows"] >= 2, timeout=4)
            self.assertFalse(self._live(sid)["watcher"]["results"])
            time.sleep(1.4)
            code, cue = self.harness.request("POST", f"/api/chief/proactive/live/{sid}/cue", {})
            self.assertEqual(code, 200, cue)
            self.assertEqual(cue["pending"]["expect"], "speak")
            self.assertEqual(cue["pending"]["trigger"], "manual_cue")
            self._push(sid, _silence_b64(), [TEST_JPEG_B64])
            state = self._wait(sid, lambda d: any(
                item.get("trigger") == "manual_cue" for item in d["watcher"].get("results") or []), timeout=5)
            hit = [item for item in state["watcher"]["results"] if item.get("trigger") == "manual_cue"][-1]
            self.assertTrue(hit["observer"])
            self.assertTrue(hit["passed"], hit["checks"])
        finally:
            self._close(sid)

    def test_live_validation_and_missing_session(self):
        code, _ = self.harness.request("GET", "/api/chief/proactive/live/rt_missing")
        self.assertEqual(code, 404)
        code, _ = self.harness.request("POST", "/api/chief/proactive/live/rt_missing/start", {})
        self.assertEqual(code, 404)
        sid = self._create_session("audio", None)
        try:
            code, _ = self.harness.request("POST", f"/api/chief/proactive/live/{sid}/start", {"auto": "yes"})
            self.assertEqual(code, 400)
            code, _ = self.harness.request("POST", f"/api/chief/proactive/live/{sid}/start", {"scenario_id": "nope"})
            self.assertEqual(code, 404)
            code, _ = self.harness.request("POST", f"/api/chief/proactive/live/{sid}/start", {"still_threshold_seconds": 0})
            self.assertEqual(code, 400)
            code, _ = self.harness.request("POST", f"/api/chief/proactive/live/{sid}/start", {"wait_timeout_seconds": 0})
            self.assertEqual(code, 400)
            code, started = self.harness.request("POST", f"/api/chief/proactive/live/{sid}/start", {
                "scenario_id": "", "auto": False, "wait_timeout_seconds": 10, "quiet_window_seconds": 5,
            })
            self.assertEqual(code, 200, started)
            self.assertTrue(started["watcher"]["enabled"])
            self.assertEqual(started["watcher"]["wait_timeout_seconds"], 10.0)
            code, stopped = self.harness.request("POST", f"/api/chief/proactive/live/{sid}/stop", {})
            self.assertEqual(code, 200)
            self.assertFalse(stopped["watcher"]["enabled"])
        finally:
            self._close(sid)
