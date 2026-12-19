"""End-to-end tests for the companion agent using the deterministic local simulator."""
from __future__ import annotations

import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path

from companion.agent import CompanionService
from companion.config import deep_merge

from tests.helpers import make_config


def drain(hub, until_type="turn.done", timeout=3.0):
    events = []
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            event = hub._subscribers.copy().pop().get(timeout=max(0.01, deadline - time.time()))
        except (queue.Empty, KeyError):
            break
        events.append(event)
        if event.get("type") == until_type:
            break
    return events


class CompanionAgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "agent.db"
        self.config = make_config(self.db_path)
        self.svc = CompanionService(self.config, db_path=self.db_path, seed=True)

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def test_arrival_greets_with_long_term_memory_and_emits_full_event_chain(self):
        subscriber = self.svc.hub.subscribe()
        result = self.svc.observe_event({
            "source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前，准备开始工作",
        })
        self.assertEqual(result["outcome"], "speak")
        self.assertIn("还剩最后两页", result["speech"])
        self.assertEqual(result["trigger"]["intent"], "greeting")
        self.assertEqual(result["trigger"]["type"], "proactive")
        trace = self.svc.store.get_trace(result["trace_id"])
        self.assertEqual(trace["status"], "complete")
        self.assertEqual(trace["kind"], "realtime")
        self.assertEqual(trace["mode"], "mock")
        memory_ids = [m["id"] for m in trace["request"]["retrieved_memories"]]
        ppt_memory = next(m for m in self.svc.store.get_memories() if m["key"] == "ppt_unfinished")
        self.assertIn(ppt_memory["id"], memory_ids)
        raw = trace["response"]["raw"]
        self.assertIn("<trigger", raw)
        self.assertIn("<speak", raw)
        self.assertIn("</speak>", raw)
        self.assertGreater(trace["meta"]["chunk_count"], 3)
        self.assertEqual(trace["meta"]["outcome"], "speak")

        # Event chain observed via the same hub used by SSE and event-feed consumers.
        events = []
        while not subscriber.empty():
            events.append(subscriber.get_nowait())
        types = [event["type"] for event in events]
        for expected in ("stage", "perception.received", "trace.started", "trigger.fired",
                         "speech.delta", "speech.done", "wm.updated", "trace.done", "turn.done",
                         "stats.updated"):
            self.assertIn(expected, types, f"missing event type: {expected}; got {types}")
        self.assertNotIn("pet.state", types)
        deltas = "".join(event["data"]["text"] for event in events if event["type"] == "speech.delta")
        self.assertEqual(deltas, result["speech"])

        wm = self.svc.store.get_working(self.svc.session_id)
        self.assertEqual(wm["presence"], "present")
        # A proactive greeting has no user turn: only the assistant turn is stored.
        self.assertEqual(len(wm["recent_turns"]), 1)
        self.assertEqual(wm["recent_turns"][0]["role"], "assistant")
        bootstrap = self.svc.get_bootstrap()
        self.assertEqual(bootstrap["stats"]["calls"]["realtime"], 1)
        self.assertEqual(bootstrap["stats"]["turns"]["fired"], 1)
        self.assertEqual(len(bootstrap["turns"]), 1)
        self.assertEqual(bootstrap["turns"][0]["role"], "assistant")
        self.assertEqual(bootstrap["turns"][0]["kind"], "proactive")
        self.assertNotIn("pet_state", bootstrap)

    def test_page_switch_sequence_listen_speak_then_cooldown_suppression(self):
        self.svc.observe_event({"source": "screen", "kind": "app_focus", "label": "切换到 PowerPoint",
                                "payload": {"app": "PowerPoint", "task": "完善项目方案 PPT"}})
        outcomes = []
        for index in range(4):
            result = self.svc.observe_event({
                "source": "screen", "kind": "page_switch",
                "label": "在方案 PPT 第 3–4 页之间反复切换",
                "payload": {"app": "PowerPoint", "from_page": 3, "to_page": 4},
            })
            outcomes.append(result)
        self.assertEqual([r["outcome"] for r in outcomes[:2]], ["listen", "listen"])
        self.assertEqual(outcomes[2]["outcome"], "speak")
        self.assertEqual(outcomes[2]["trigger"]["intent"], "focus_support")
        self.assertIn("这一页是不是有点难组织", outcomes[2]["speech"])
        self.assertEqual(outcomes[2]["trace"]["meta"]["intent"], "focus_support")
        self.assertEqual(outcomes[3]["outcome"], "suppressed")
        self.assertIn("冷却", outcomes[3]["decisions"][0]["reason"])
        event4 = self.svc.store.list_perceptions(self.svc.session_id)[-1]
        self.assertEqual(event4["outcome"]["outcome"], "suppressed")
        self.assertIn("冷却", event4["outcome"]["gate_reason"])
        # The model still generated speech text in the raw stream, but the gate kept it from output.
        trace4 = self.svc.store.get_trace(outcomes[3]["trace_id"])
        self.assertIn("<speak", trace4["response"]["raw"])
        stats = self.svc.store.stats(self.svc.session_id)
        self.assertEqual(stats["turns"]["fired"], 1)
        self.assertEqual(stats["turns"]["suppressed"], 1)
        self.assertEqual(stats["calls"]["realtime"], 5)

    def test_presence_leave_keeps_quiet_then_return_greets_again(self):
        self.svc.observe_event({"source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前"})
        leave = self.svc.observe_event({"source": "camera", "kind": "presence_leave", "label": "用户离开电脑，去休息一会儿"})
        self.assertEqual(leave["outcome"], "listen")
        wm = self.svc.store.get_working(self.svc.session_id)
        self.assertEqual(wm["presence"], "away")
        self.assertIn("保持安静", wm["scene"])
        back = self.svc.observe_event({"source": "camera", "kind": "presence_enter", "label": "用户回到电脑前"})
        self.assertEqual(back["outcome"], "speak")
        self.assertEqual(back["trigger"]["intent"], "return_greeting")
        self.assertIn("回来啦", back["speech"])
        self.assertEqual(self.svc.store.get_working(self.svc.session_id)["presence"], "present")

    def test_chat_updates_working_memory_and_offline_consolidation_dedupes(self):
        greeting = self.svc.observe_event({"source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前"})
        self.assertIn("还剩最后两页", greeting["speech"])
        self.svc.observe_event({"source": "screen", "kind": "app_focus", "label": "切换到 PowerPoint",
                                "payload": {"app": "PowerPoint", "task": "完善项目方案 PPT"}})
        reply = self.svc.chat("对，感觉有点乱")
        self.assertEqual(reply["outcome"], "speak")
        self.assertEqual(reply["trigger"]["type"], "reply")
        self.assertIn("先说现状", reply["speech"])
        wm = self.svc.store.get_working(self.svc.session_id)
        self.assertIn("梳理当前 PPT 页面逻辑", wm["open_loops"])
        self.assertEqual(wm["last_user_message"], "对，感觉有点乱")
        self.assertEqual(wm["recent_turns"][-1]["text"], reply["speech"])

        voice = self.svc.observe_event({
            "source": "audio", "kind": "utterance",
            "label": "对了，下午两点还有项目会，我想加个竞品分析",
            "payload": {"text": "对了，下午两点还有项目会，我想加个竞品分析"},
        })
        self.assertEqual(voice["outcome"], "speak")
        self.assertEqual(voice["trigger"]["type"], "reply")
        wm = self.svc.store.get_working(self.svc.session_id)
        self.assertTrue(any("下午两点项目会" in loop for loop in wm["open_loops"]))
        self.assertTrue(any("竞品" in loop for loop in wm["open_loops"]))
        self.assertIn("竞品分析", wm["active_goal"])

        before = len(self.svc.store.get_memories())
        self.assertEqual(before, 4)
        first = self.svc.consolidate()
        self.assertEqual(first["status"], "complete")
        self.assertEqual(first["summary"]["create"], 3)
        self.assertEqual(first["summary"]["error"], 0)
        keys = {op["key"] for op in first["operations"]}
        self.assertEqual(keys, {"ppt_page_logic", "competitor_analysis", "meeting_1400"})
        after_first = len(self.svc.store.get_memories())
        self.assertEqual(after_first, 7)

        second = self.svc.consolidate()
        self.assertEqual(second["status"], "complete")
        self.assertEqual(second["summary"]["reinforce"], 3)
        self.assertEqual(second["summary"]["create"], 0)
        self.assertEqual(len(self.svc.store.get_memories()), after_first)
        traced = self.svc.store.get_trace(second["trace_id"])
        self.assertEqual(traced["kind"], "offline")
        self.assertEqual(traced["mode"], "mock")
        self.assertEqual(traced["meta"]["outcome"], "complete")
        self.assertEqual(traced["meta"]["operation_count"], 3)
        self.assertIn('"operations"', traced["response"]["raw"])
        stats = self.svc.store.stats(self.svc.session_id)
        self.assertEqual(stats["calls"]["offline"], 2)
        self.assertEqual(stats["calls"]["realtime"], 4)
        self.assertEqual(stats["memories"]["total"], 7)

    def test_new_session_keeps_long_term_memory_and_recalls_it(self):
        self.svc.observe_event({"source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前"})
        self.svc.chat("对，感觉有点乱")
        self.svc.consolidate()
        memories_before = self.svc.store.get_memories()
        old_session = self.svc.session_id
        new = self.svc.new_session("第二天")
        self.assertNotEqual(new["session"]["id"], old_session)
        self.assertEqual(len(self.svc.store.get_memories()), len(memories_before))
        wm = self.svc.store.get_working(self.svc.session_id)
        self.assertEqual(wm["presence"], "unknown")
        self.assertEqual(wm["recent_turns"], [])
        self.assertEqual(wm["open_loops"], [])
        reply = self.svc.chat("你还记得昨天那份方案吗？")
        self.assertEqual(reply["outcome"], "speak")
        self.assertIn("还剩最后两页", reply["speech"])
        trace = self.svc.store.get_trace(reply["trace_id"])
        ppt_id = next(m["id"] for m in memories_before if m["key"] == "ppt_unfinished")
        self.assertIn(ppt_id, [m["id"] for m in trace["request"]["retrieved_memories"]])

    def test_quiet_mode_suppresses_proactive_but_allows_direct_reply(self):
        self.svc.update_settings({"quiet_mode": True})
        result = self.svc.observe_event({"source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前"})
        self.assertEqual(result["outcome"], "suppressed")
        self.assertIn("安静模式", result["decisions"][0]["reason"])
        self.assertEqual(result["speech"], "")
        reply = self.svc.chat("你好")
        self.assertEqual(reply["outcome"], "speak")
        self.assertEqual(reply["trigger"]["type"], "reply")
        self.svc.update_settings({"quiet_mode": False})
        self.assertFalse(self.svc.settings["quiet_mode"])
        self.assertNotIn("pet_state", self.svc.get_bootstrap())

    def test_clear_working_does_not_touch_long_term_memory(self):
        self.svc.observe_event({"source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前"})
        count_before = len(self.svc.store.get_memories())
        wm = self.svc.clear_working()
        self.assertEqual(wm["presence"], "unknown")
        self.assertEqual(wm["recent_turns"], [])
        self.assertEqual(wm["scene"], "工作记忆已清空，等待新的感知信号")
        self.assertEqual(len(self.svc.store.get_memories()), count_before)
        self.assertEqual(self.svc.store.stats(self.svc.session_id)["memories"]["total"], count_before)

    def test_reset_demo_restores_seed_state(self):
        self.svc.observe_event({"source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前"})
        self.svc.chat("对，感觉有点乱")
        self.svc.consolidate()
        self.svc.update_settings({"quiet_mode": True})
        reset = self.svc.reset_demo()
        self.assertEqual(len(self.svc.store.get_memories()), 4)
        self.assertEqual(self.svc.store.stats(self.svc.session_id)["calls"]["total"], 0)
        self.assertFalse(self.svc.settings["quiet_mode"])
        self.assertEqual(self.svc.store.get_working(self.svc.session_id)["presence"], "unknown")
        self.assertEqual(reset["session"]["id"], self.svc.session_id)

    def test_update_settings_validation(self):
        clamped = self.svc.update_settings({"cooldown_seconds": 9999, "min_confidence": -2})
        self.assertEqual(clamped["cooldown_seconds"], 600.0)
        self.assertEqual(clamped["min_confidence"], 0.3)
        with self.assertRaises(ValueError):
            self.svc.update_settings({"cooldown_seconds": "not-a-number"})
        with self.assertRaises(ValueError):
            self.svc.update_settings({"min_confidence": float("nan")})


class InterruptTests(unittest.TestCase):
    def test_interrupt_mid_stream_cancels_and_keeps_partial_out_of_turns(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        db_path = Path(tmp.name) / "interrupt.db"
        config = make_config(db_path, overrides={"agent": {"mock_initial_delay_ms": 20, "mock_chunk_delay_ms": 22}})
        svc = CompanionService(config, db_path=db_path, seed=True)
        try:
            subscriber = svc.hub.subscribe()
            box = {}
            worker = threading.Thread(target=lambda: box.update(result=svc.chat("对，感觉有点乱")))
            worker.start()
            speech_done = None
            seen_delta = False
            deadline = time.time() + 4.0
            while time.time() < deadline:
                try:
                    event = subscriber.get(timeout=0.2)
                except queue.Empty:
                    continue
                if event["type"] == "speech.delta" and not seen_delta:
                    seen_delta = True
                    interrupted = svc.interrupt()
                    self.assertTrue(interrupted["interrupted"])
                if event["type"] == "speech.done":
                    speech_done = event["data"]
                    break
            worker.join(timeout=3.0)
            self.assertFalse(worker.is_alive())
            self.assertTrue(seen_delta)
            self.assertIsNotNone(speech_done)
            self.assertTrue(speech_done["cancelled"])
            result = box["result"]
            self.assertEqual(result["outcome"], "cancelled")
            self.assertEqual(result["trace"]["status"], "cancelled")
            self.assertFalse(svc.is_generating())
            turns = svc.store.get_turns(svc.session_id)
            self.assertEqual([t["role"] for t in turns], ["user"])
            self.assertEqual(svc.store.list_perceptions(svc.session_id)[-1]["outcome"]["outcome"], "cancelled")
            # A follow-up turn must work normally because the cancel flag is reset per turn.
            follow = svc.chat("你好")
            self.assertEqual(follow["outcome"], "speak")
            self.assertTrue(follow["speech"])
        finally:
            svc.close()
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
