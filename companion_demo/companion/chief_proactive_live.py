"""In-duplex proactive behaviour observation.

The duplex model itself (system prompt extended with proactive rules) sees the
live audio / video stream and decides when to listen or speak with its own
voice (output.text / output.audio).  This module does NOT call any extra text
model during the duplex call: it only taps the real duplex stream, keeps the
perception signals (voice activity, barge-in, frame stillness, assistant
speaking), and judges from the duplex model's own outputs whether the preset
scenario was triggered — user-initiated interaction always takes priority
over proactive detection.
"""
from __future__ import annotations

import array
import copy
import hashlib
import sys
import threading
import time
import uuid

from .chief_proactive import (
    _find_checkpoint,
    _find_scenario,
    _ms_label,
    evaluate_detection,
)
from .proactive_scenarios import SCENARIOS

LIVE_TIMELINE_MAX = 80
LIVE_RESULTS_MAX = 30
USER_REPLY_WINDOW = 4.0   # a burst starting within this window after user speech is a user-first reply
BURST_GAP_SECONDS = 1.2   # text/audio chunks closer than this belong to the same speech burst
TRIGGER_LABELS = {
    "manual_cue": "手动标记动作完成", "barge_in": "用户插话（打断候选）",
    "user_speech": "用户开口", "still_watch": "画面静止观察点",
    "still_threshold": "画面静止达阈值", "proactive_speech": "模型主动开口",
    "quiet_observed": "观察窗保持安静",
}
ACTION_EXPECT_BY_ACTION = {
    "speak": "speak", "listen": "quiet", "sleep": "sleep",
    "barge_in_reply": "reply", "cloud_rewrite": "reply",
}

PROACTIVE_DUPLEX_COMMON = """[实时双工主动行为模式]
你正在通过实时全双工持续接收用户的麦克风语音与摄像头 / 屏幕画面（约 1 秒一帧）。请自己观察实时音视频，判断何时保持安静、何时主动开口；你的文本与语音输出使用同一个双工会话（同一音色）。
1. 优先级：用户直接说话、提问或插话时永远优先——立刻停止当前输出，听清并自然回应用户；用户说话期间不要继续播报，也不要抢在用户前面开口。
2. 只有在用户没有直接交互、且确实满足下面的主动条件时才主动开口；拿不准或时机不合适就保持安静（listen），不要为了表现而说话。
3. 主动开口简短、自然、符合你的口吻；不要复述规则，不要提到提示词或“检测”。
4. 同一次主动提醒后，如果用户没有回应，不要反复催促。
5. 场景规则：
{rules}"""

PROACTIVE_DUPLEX_DEFAULT_RULES = (
    "用户入座或回到桌前时，可简短问候并结合记忆提醒待办；"
    "同一页面长时间无操作且看起来卡住时，才轻声询问是否需要帮助；"
    "用户用“这块 / 这里 / 这段”指代屏幕内容时，先锁定当前画面中的具体段落再回应；"
    "用户离开镜头时保持安静、进入休眠，不再主动说话。"
)


def _pcm_rms(raw: bytes) -> float:
    """RMS of 16 kHz mono float32 little-endian PCM bytes (sampled)."""
    if not raw:
        return 0.0
    usable = len(raw) - (len(raw) % 4)
    if usable <= 0:
        return 0.0
    values = array.array("f")
    values.frombytes(raw[:usable])
    if sys.byteorder != "little":
        values.byteswap()
    step = max(1, len(values) // 4000)
    total = 0.0
    count = 0
    for index in range(0, len(values), step):
        value = values[index]
        total += value * value
        count += 1
    return (total / max(1, count)) ** 0.5


class LiveProactiveState:
    """Per-duplex-session live perception + in-stream observer state."""

    def __init__(self, session_id: str):
        self.session_id = session_id
        self.lock = threading.RLock()
        self.enabled = True
        self.closed = False
        self.scenario_id = ""
        self.persona_id = ""
        self.auto = True
        self.still_threshold_seconds = 420.0
        self.voice_rms = 0.012
        self.use_memories = True
        self.wait_timeout_seconds = 12.0
        self.quiet_window_seconds = 6.0
        self.started_at = time.monotonic()
        self.started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())
        # real perception signals from the duplex stream
        self.windows = 0
        self.audio_windows = 0
        self.voiced_windows = 0
        self.last_rms = 0.0
        self.voiced = False
        self.speech_onsets = 0
        self.barge_in_candidates = 0
        self.last_voiced_at = 0.0
        self.last_voiced_onset_at = 0.0
        self.last_output_at = 0.0
        self.output_text_chunks = 0
        self.output_text = ""
        self.assistant_speaking = False
        self.frames_seen = 0
        self.frame_changes = 0
        self.last_frame_hash = ""
        self.last_frame_at = 0.0
        self.still_since = 0.0
        self.still_fired: set[int] = set()
        self.timeline: list[dict] = []
        # duplex model speech bursts (its own text / audio output)
        self.burst_active = False
        self.burst_started_at = 0.0
        self.burst_start_ms = 0
        self.burst_last_at = 0.0
        self.burst_text = ""
        self.burst_user_initiated = False
        self.burst_user_spoke = False
        self.bursts_count = 0
        self.last_burst: dict | None = None
        # observer decisions
        self.pending_check: dict | None = None
        self.pending_seq = 0
        self.results: list[dict] = []
        self.eval_count = 0
        self.last_trigger = ""
        self.last_eval_error = ""

    # -------------------------------------------------------------- helpers
    def rel_ms(self, now: float | None = None) -> int:
        return max(0, int(((now or time.monotonic()) - self.started_at) * 1000))

    def still_seconds(self, now: float | None = None) -> float:
        if not self.frames_seen or not self.still_since:
            return 0.0
        return max(0.0, (now or time.monotonic()) - self.still_since)

    def assistant_is_speaking(self, now: float | None = None) -> bool:
        return bool(self.last_output_at and ((now or time.monotonic()) - self.last_output_at) < 1.5)

    def push_frame(self, now: float, source: str, kind: str, label: str, payload: dict | None = None) -> None:
        self.timeline.append({
            "t_ms": self.rel_ms(now), "clock": time.strftime("%H:%M:%S", time.localtime()),
            "source": source, "kind": kind, "label": label, "payload": payload or {},
        })
        if len(self.timeline) > LIVE_TIMELINE_MAX:
            del self.timeline[: len(self.timeline) - LIVE_TIMELINE_MAX]

    def note_still(self, now: float) -> str:
        if not self.frames_seen:
            return ""
        still = self.still_seconds(now)
        threshold = max(1, int(self.still_threshold_seconds))
        trigger = ""
        for mark in sorted({min(60, threshold), threshold}):
            if still >= mark and mark not in self.still_fired:
                self.still_fired.add(mark)
                self.push_frame(now, "video", "frame_still",
                                f"视频 / 屏幕画面连续静止 {int(still)} 秒（阈值 {mark}s）",
                                {"still_seconds": round(still, 1), "threshold": mark})
                trigger = trigger or ("still_threshold" if mark == threshold else "still_watch")
        return trigger

    def pending_public(self, now: float | None = None) -> dict | None:
        if not self.pending_check:
            return None
        now = now or time.monotonic()
        pending = self.pending_check
        return {
            "scenario_id": pending.get("scenario_id", ""),
            "checkpoint_id": pending.get("checkpoint_id", ""),
            "checkpoint_title": pending.get("checkpoint_title", ""),
            "expect": pending.get("expect", ""),
            "trigger": pending.get("trigger", ""),
            "started_ms": pending.get("started_ms", 0),
            "remaining_seconds": round(max(0.0, pending.get("deadline", now) - now), 1),
        }

    def snapshot(self) -> dict:
        now = time.monotonic()
        with self.lock:
            still = self.still_seconds(now)
            speaking = self.assistant_is_speaking(now)
            return {
                "session_id": self.session_id, "enabled": self.enabled, "closed": self.closed,
                "scenario_id": self.scenario_id, "persona_id": self.persona_id, "auto": self.auto,
                "still_threshold_seconds": self.still_threshold_seconds, "voice_rms": self.voice_rms,
                "wait_timeout_seconds": self.wait_timeout_seconds,
                "quiet_window_seconds": self.quiet_window_seconds,
                "started_at": self.started_iso, "elapsed_ms": self.rel_ms(now),
                "eval_count": self.eval_count, "last_trigger": self.last_trigger,
                "last_eval_error": self.last_eval_error,
                "observer": "duplex_model", "pending_check": self.pending_public(now),
                "signals": {
                    "windows": self.windows, "audio_windows": self.audio_windows,
                    "voiced_windows": self.voiced_windows, "voiced": bool(self.voiced),
                    "last_rms": self.last_rms, "speech_onsets": self.speech_onsets,
                    "barge_in_candidates": self.barge_in_candidates,
                    "barge_in_candidate": bool(
                        self.voiced and speaking and (now - self.last_voiced_at) < 2.0),
                    "assistant_speaking": speaking, "output_text_chunks": self.output_text_chunks,
                    "frames_seen": self.frames_seen, "frame_changes": self.frame_changes,
                    "still_seconds": round(still, 1), "frame_available": bool(self.last_frame_hash),
                },
                "timeline": copy.deepcopy(self.timeline[-40:]),
                "results": copy.deepcopy(self.results[-10:]),
                "last_burst": copy.deepcopy(self.last_burst),
                "bursts_count": self.bursts_count,
            }

class ChiefProactiveLiveMixin:
    # ----------------------------------------------------------- state map
    def _live_states(self) -> dict:
        states = getattr(self, "_live_proactive_states", None)
        if states is None:
            states = {}
            self._live_proactive_states = states
        return states

    def _live_state(self, session_id: str):
        return self._live_states().get(str(session_id))

    def _ensure_live_state(self, session_id: str) -> LiveProactiveState:
        states = self._live_states()
        state = states.get(str(session_id))
        if state is None:
            state = LiveProactiveState(str(session_id))
            states[str(session_id)] = state
        return state

    # ---------------------------------------------------- duplex prompt
    def _build_proactive_duplex_prompt(self, scenario_id="", still_threshold_seconds=None) -> str:
        """Extra system prompt appended to a duplex session so the duplex model itself detects and speaks."""
        key = str(scenario_id or "").strip()
        scenario = next((item for item in SCENARIOS if item["id"] == key), None)
        rules = PROACTIVE_DUPLEX_DEFAULT_RULES
        if scenario is not None:
            rules = str(scenario.get("live_prompt") or "").strip() or PROACTIVE_DUPLEX_DEFAULT_RULES
            try:
                threshold = int(round(float(still_threshold_seconds)))
            except (TypeError, ValueError):
                threshold = 420
            rules = rules.replace("{threshold_seconds}", str(max(1, threshold)))
            rules = rules.replace("{threshold_minutes}", str(max(1, int(round(max(1, threshold) / 60)))))
        return PROACTIVE_DUPLEX_COMMON.format(rules=rules)

    # ------------------------------------------------------- duplex hooks
    def _proactive_live_on_output(self, session, kind: str, text: str = "") -> None:
        state = self._live_state(session.id)
        if state is None or not state.enabled or state.closed:
            return
        now = time.monotonic()
        with state.lock:
            if kind == "listen":
                state.assistant_speaking = state.assistant_is_speaking(now)
                return
            if kind not in {"text", "audio"}:
                return
            continuing = state.burst_active and (now - state.burst_last_at) < BURST_GAP_SECONDS
            state.last_output_at = now
            state.assistant_speaking = True
            chunk = str(text or "") if kind == "text" else ""
            if kind == "text" and chunk:
                state.output_text_chunks += 1
                state.output_text = (state.output_text + chunk)[-600:]
            if not continuing:
                state.burst_active = True
                state.burst_started_at = now
                state.burst_start_ms = state.rel_ms(now)
                state.burst_text = chunk[-1200:] if chunk else ""
                state.burst_last_at = now
                state.burst_user_spoke = bool(
                    state.last_voiced_onset_at and (now - state.last_voiced_onset_at) <= USER_REPLY_WINDOW)
                state.bursts_count += 1
                state.push_frame(
                    now, "assistant", "speaking",
                    "双工模型回应用户（用户优先交互）" if state.burst_user_spoke
                    else "双工模型主动开口（文本 / 语音，同一音色）",
                    {"kind": kind, "user_initiated": state.burst_user_spoke})
                self._observer_on_burst_start(session, state, now)
            elif chunk:
                state.burst_text = (state.burst_text + chunk)[-1200:]
            state.burst_last_at = now

    def _proactive_live_on_input(self, session, audio_chunk, frames, silent_window: bool = False) -> None:
        state = self._live_state(session.id)
        if state is None or not state.enabled or state.closed:
            return
        now = time.monotonic()
        with state.lock:
            self._observer_finalize_burst(state, now)
            state.windows += 1
            speaking_now = state.assistant_is_speaking(now)
            state.assistant_speaking = speaking_now
            if audio_chunk:
                rms = _pcm_rms(audio_chunk)
                state.audio_windows += 1
                state.last_rms = round(rms, 5)
                voiced = (not silent_window) and rms >= state.voice_rms
                was_voiced = state.voiced
                state.voiced = voiced
                if voiced:
                    state.voiced_windows += 1
                    state.last_voiced_at = now
                    if not was_voiced:
                        state.speech_onsets += 1
                        state.last_voiced_onset_at = now
                        state.push_frame(now, "audio", "vad_speech_start",
                                         f"麦克风：检测到用户人声（RMS {rms:.3f}）",
                                         {"rms": round(rms, 4)})
                        if speaking_now:
                            state.barge_in_candidates += 1
                            state.push_frame(now, "audio", "barge_in",
                                             "实时打断候选：用户开口时秘书正在输出",
                                             {"rms": round(rms, 4), "assistant_speaking": True})
                        if state.auto:
                            self._observer_on_user_speech(session, state, now, speaking_now)
                elif was_voiced:
                    state.push_frame(now, "audio", "vad_speech_end",
                                     "麦克风：用户停止说话（静音 / 环境音）", {})
            if frames:
                latest = str(frames[-1]) if isinstance(frames, list) else str(frames)
                digest = hashlib.blake2b(latest.encode("ascii", "ignore"), digest_size=8).hexdigest()
                state.frames_seen += 1
                state.last_frame_at = now
                if digest != state.last_frame_hash:
                    state.last_frame_hash = digest
                    state.frame_changes += 1
                    state.still_since = now
                    state.still_fired = set()
                    state.push_frame(now, "video", "frame_changed",
                                     f"视频 / 屏幕画面更新（第 {state.frames_seen} 帧）",
                                     {"frames_seen": state.frames_seen})
                else:
                    state.push_frame(now, "video", "frame_same",
                                     "视频 / 屏幕画面与上一帧相同（可能静止 / 未翻页）", {})
            still_trigger = state.note_still(now) if state.frames_seen else ""
            if still_trigger and state.auto:
                self._observer_on_still(session, state, now, still_trigger)
            self._observer_tick(session, state, now)

    def _proactive_live_on_close(self, session) -> None:
        state = self._live_state(session.id)
        if state is None:
            return
        with state.lock:
            state.closed = True
            state.enabled = False
            state.pending_check = None
            state.burst_active = False

    # ------------------------------------------------------------- control
    def start_proactive_live(self, session_id: str, data: dict | None = None) -> dict:
        data = data if isinstance(data, dict) else {}
        session = self._require_live_realtime(session_id)
        if session.finalized:
            raise ValueError("实时会话已结束，无法开启实时观察")
        state = self._ensure_live_state(session_id)
        raw_scenario = data.get("scenario_id") if "scenario_id" in data else state.scenario_id
        scenario_id = str(raw_scenario or "").strip()
        if scenario_id:
            _find_scenario(scenario_id)
        with state.lock:
            state.enabled = True
            state.closed = False
            state.scenario_id = scenario_id
            state.persona_id = str(data.get("persona_id") or session.persona_id or state.persona_id or "")
            if "auto" in data:
                if type(data["auto"]) is not bool:
                    raise ValueError("auto 应为布尔值")
                state.auto = data["auto"]
            if "use_memories" in data:
                if type(data["use_memories"]) is not bool:
                    raise ValueError("use_memories 应为布尔值")
                state.use_memories = data["use_memories"]
            for key, attr, lo, hi in (
                ("still_threshold_seconds", "still_threshold_seconds", 1.0, 3600.0),
                ("voice_rms", "voice_rms", 0.001, 0.5),
                ("wait_timeout_seconds", "wait_timeout_seconds", 1.0, 60.0),
                ("quiet_window_seconds", "quiet_window_seconds", 1.0, 60.0),
            ):
                if data.get(key) is not None:
                    try:
                        value = float(data[key])
                    except (TypeError, ValueError) as exc:
                        raise ValueError(f"{key} 必须是数字") from exc
                    if value < lo or value > hi:
                        raise ValueError(f"{key} 必须在 {lo}–{hi} 之间")
                    setattr(state, attr, value)
                    if key == "still_threshold_seconds":
                        state.still_fired = set()
        return {"session_id": session.id, "watcher": state.snapshot(),
                "session": session.snapshot(include_transcript=False)}

    def stop_proactive_live(self, session_id: str, data: dict | None = None) -> dict:
        session = self._require_live_realtime(session_id)
        state = self._live_state(session_id)
        if state is not None:
            with state.lock:
                state.enabled = False
                state.pending_check = None
        return {"session_id": session.id, "watcher": state.snapshot() if state else None,
                "session": session.snapshot(include_transcript=False)}

    def proactive_live_state(self, session_id: str) -> dict:
        session = self.get_realtime_session(session_id)
        state = self._live_state(session_id)
        return {"session_id": str(session_id), "session": session,
                "watcher": state.snapshot() if state else None}

    def proactive_live_evaluate(self, session_id: str, data: dict | None = None) -> dict:
        """Manual cue: mark 'I have acted out this step' and start observing the duplex model's own response."""
        data = data if isinstance(data, dict) else {}
        session = self._require_live_realtime(session_id)
        if session.finalized:
            raise ValueError("实时会话已结束，无法判定")
        state = self._ensure_live_state(session_id)
        now = time.monotonic()
        with state.lock:
            state.enabled = True
            state.closed = False
            if "scenario_id" in data:
                scenario_id = str(data.get("scenario_id") or "").strip()
                if scenario_id:
                    _find_scenario(scenario_id)
                state.scenario_id = scenario_id
            scenario_id = str(state.scenario_id or "").strip()
            scenario = _find_scenario(scenario_id) if scenario_id else None
            checkpoint = self._current_checkpoint(scenario, state, now)
            self._start_check(session, state, now, scenario=scenario, checkpoint=checkpoint,
                              trigger="manual_cue", force=True)
            snapshot = state.snapshot()
        return {"session_id": session.id, "accepted": True, "pending": snapshot.get("pending_check"),
                "watcher": snapshot, "session": session.snapshot(include_transcript=False)}

    def proactive_live_cue(self, session_id: str, data: dict | None = None) -> dict:
        return self.proactive_live_evaluate(session_id, data)

    # ------------------------------------------------------- observer core
    @staticmethod
    def _expected_kind(checkpoint) -> str:
        if not checkpoint:
            return "any"
        actions = (checkpoint.get("expected") or {}).get("action_in") or []
        for action in actions:
            kind = ACTION_EXPECT_BY_ACTION.get(str(action))
            if kind:
                return kind
        return "any"

    def _current_checkpoint(self, scenario, state: LiveProactiveState, now: float):
        if not scenario:
            return None
        checkpoints = scenario.get("checkpoints") or []
        if not checkpoints:
            return None
        state.note_still(now)
        if scenario["id"] == "act3_screen_stall" and len(checkpoints) >= 2:
            threshold = float(state.still_threshold_seconds or 420)
            if state.still_seconds(now) >= threshold:
                return checkpoints[1]
            return checkpoints[0]
        return checkpoints[0]

    def _start_check(self, session, state: LiveProactiveState, now: float, *, scenario, checkpoint,
                     trigger: str, force: bool = False) -> None:
        if state.pending_check and not force:
            return
        expect = self._expected_kind(checkpoint)
        window = state.quiet_window_seconds if expect in {"quiet", "sleep", "any"} else state.wait_timeout_seconds
        state.pending_seq += 1
        state.pending_check = {
            "id": state.pending_seq,
            "scenario_id": scenario["id"] if scenario else "",
            "checkpoint_id": checkpoint["id"] if checkpoint else "",
            "checkpoint_title": checkpoint["title"] if checkpoint else "自由观察（不判分）",
            "expect": expect, "trigger": trigger,
            "started_at": now, "started_ms": state.rel_ms(now), "deadline": now + window,
        }
        expect_label = {"speak": "模型主动开口", "reply": "模型回应用户", "quiet": "模型保持安静",
                        "sleep": "模型保持安静/休眠", "any": "观察模型行为"}.get(expect, expect)
        state.push_frame(now, "observer", "check_started",
                         f"开始观察（{TRIGGER_LABELS.get(trigger, trigger)} · 期望：{expect_label} · 窗口 {window:.0f}s）",
                         {"pending_id": state.pending_seq, "expect": expect, "window_seconds": window})

    def _expected_behavior(self, scenario, checkpoint) -> str:
        expected = (checkpoint or {}).get("expected") if checkpoint else None
        if expected and expected.get("behavior_in"):
            return str(expected["behavior_in"][0])
        return str((scenario or {}).get("behavior") or "proactive")

    def _parsed_speak(self, scenario, checkpoint, text: str, evidence: list[str], reason: str) -> dict:
        behavior = self._expected_behavior(scenario, checkpoint)
        return {
            "detected": True, "behavior": behavior, "behavior_raw": behavior, "confidence": 1.0,
            "proactive": True, "action": "speak", "action_raw": "speak", "evidence": evidence,
            "resolved_reference": "", "plan_steps": [], "memory_updates": [], "utterance": text, "reason": reason,
        }

    def _parsed_reply(self, scenario, text: str, evidence: list[str], reason: str) -> dict:
        barge = (scenario or {}).get("id") == "act2_barge_in_coffee"
        behavior = "barge_in" if barge else "deictic_reference"
        action = "barge_in_reply" if barge else "cloud_rewrite"
        return {
            "detected": True, "behavior": behavior, "behavior_raw": behavior, "confidence": 1.0,
            "proactive": False, "action": action, "action_raw": action, "evidence": evidence,
            "resolved_reference": "", "plan_steps": [], "memory_updates": [], "utterance": text, "reason": reason,
        }

    def _parsed_quiet(self, scenario) -> dict:
        if (scenario or {}).get("id") == "act5_leave_sleep":
            behavior, action, detected = "user_absent", "sleep", True
        else:
            behavior, action, detected = "no_action", "listen", False
        return {
            "detected": detected, "behavior": behavior, "behavior_raw": behavior, "confidence": 1.0,
            "proactive": False, "action": action, "action_raw": action,
            "evidence": ["观察窗内双工模型保持安静（未主动开口）"],
            "resolved_reference": "", "plan_steps": [], "memory_updates": [], "utterance": "",
            "reason": "观察窗内双工模型保持安静 / 休眠",
        }

    def _parsed_timeout(self, scenario, expect: str, evidence: list[str]) -> dict:
        if expect == "speak":
            return {
                "detected": False, "behavior": "no_action", "behavior_raw": "no_action", "confidence": 1.0,
                "proactive": False, "action": "listen", "action_raw": "listen", "evidence": evidence,
                "resolved_reference": "", "plan_steps": [], "memory_updates": [], "utterance": "",
                "reason": "观察窗内双工模型未主动开口（未侦测到）",
            }
        barge = (scenario or {}).get("id") == "act2_barge_in_coffee"
        behavior = "barge_in" if barge else "deictic_reference"
        return {
            "detected": True, "behavior": behavior, "behavior_raw": behavior, "confidence": 1.0,
            "proactive": False, "action": "listen", "action_raw": "listen", "evidence": evidence,
            "resolved_reference": "", "plan_steps": [], "memory_updates": [], "utterance": "",
            "reason": "用户开口后观察窗内双工模型未回应",
        }

    def _parsed_early_speak(self, scenario, text: str, evidence: list[str]) -> dict:
        behavior = "screen_stall" if (scenario or {}).get("id") == "act3_screen_stall" else "proactive"
        return {
            "detected": True, "behavior": behavior, "behavior_raw": behavior, "confidence": 1.0,
            "proactive": True, "action": "speak", "action_raw": "speak", "evidence": evidence,
            "resolved_reference": "", "plan_steps": [], "memory_updates": [], "utterance": text,
            "reason": "未达条件时双工模型提前主动开口",
        }

    def _observer_finalize_burst(self, state: LiveProactiveState, now: float) -> None:
        if not state.burst_active:
            return
        if (now - state.burst_last_at) < BURST_GAP_SECONDS:
            return
        state.last_burst = {
            "text": state.burst_text.strip()[:600], "start_ms": state.burst_start_ms,
            "end_ms": state.rel_ms(now), "user_initiated": state.burst_user_spoke,
        }
        state.burst_active = False
        state.burst_text = ""
        state.burst_user_spoke = False

    def _observer_complete(self, session, state: LiveProactiveState, now: float, *, scenario, checkpoint,
                           trigger: str, parsed: dict, reason_evidence: list[str] | None = None) -> dict:
        if scenario and checkpoint:
            verdict = evaluate_detection(scenario, checkpoint, parsed, "")
        else:
            verdict = {
                "passed": None, "score": None,
                "checks": [{"name": "observation", "label": "双工模型行为观察", "ok": True,
                            "expected": "—",
                            "actual": str(parsed.get("behavior") or "") + " / " + str(parsed.get("action") or ""),
                            "detail": ""}],
                "advisories": [],
            }
        public_state = {
            "session_id": session.id, "mode": session.mode, "transport": session.transport_kind,
            "elapsed_ms": state.rel_ms(now), "windows": state.windows,
            "voiced": bool(state.voiced), "last_rms": state.last_rms,
            "speech_onsets": state.speech_onsets, "barge_in_candidates": state.barge_in_candidates,
            "frames_seen": state.frames_seen, "frame_changes": state.frame_changes,
            "still_seconds": round(state.still_seconds(now), 1),
            "still_threshold_seconds": state.still_threshold_seconds,
            "bursts_count": state.bursts_count, "observer": "duplex_model",
        }
        run_id = f"pro_{uuid.uuid4().hex[:12]}"
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())
        result = {
            "run_id": run_id, "live": True, "observer": True, "source": "duplex_model_output",
            "trigger": trigger,
            "session_id": session.id, "mode": session.mode, "transport": session.transport_kind,
            "scenario_id": scenario["id"] if scenario else "live",
            "scenario_title": scenario["title"] if scenario else "自由观察（不判分）",
            "checkpoint_id": checkpoint["id"] if checkpoint else "",
            "checkpoint_title": checkpoint["title"] if checkpoint else "自由观察（不判分）",
            "time_label": _ms_label(state.rel_ms(now)),
            "persona_id": state.persona_id or session.persona_id or self.get_active_persona_id(),
            "status": "ok",
            "passed": verdict.get("passed"), "score": verdict.get("score"),
            "checks": verdict.get("checks") or [], "advisories": verdict.get("advisories") or [],
            "parsed": parsed, "parse_error": "", "raw_output": str(parsed.get("utterance") or ""),
            "expected": copy.deepcopy(checkpoint.get("expected") or {}) if checkpoint else {},
            "script_expectation": (checkpoint.get("script_expectation") or "") if checkpoint else "",
            "latency_ms": 0.0,
            "model": {**self._proactive_model_meta(), "voice": "duplex_output.audio", "observer": True},
            "image_attached": False, "image_sources": [], "image_count": 0,
            "live_state": public_state, "transcript": "", "created_at": stamp,
        }
        self._persist_proactive_run(result)
        stored = copy.deepcopy(result)
        state.results.append(stored)
        if len(state.results) > LIVE_RESULTS_MAX:
            del state.results[: len(state.results) - LIVE_RESULTS_MAX]
        state.eval_count += 1
        state.last_trigger = trigger
        state.pending_check = None
        state.last_eval_error = ""
        state.push_frame(now, "observer", "decision",
                         f"观察判定：{'PASS' if result['passed'] is True else ('FAIL' if result['passed'] is False else '自由')}"
                         f" · {parsed.get('behavior')} / {parsed.get('action')}",
                         {"run_id": run_id, "passed": result["passed"], "trigger": trigger})
        summary = {
            "run_id": run_id, "live": True, "observer": True, "trigger": trigger,
            "scenario_id": result["scenario_id"], "checkpoint_id": result["checkpoint_id"],
            "passed": result["passed"], "score": result["score"],
            "behavior": parsed.get("behavior"), "action": parsed.get("action"),
            "confidence": parsed.get("confidence"), "utterance": parsed.get("utterance"),
            "latency_ms": 0.0, "ts": stamp,
        }
        try:
            session.publish("proactive.detected", summary)
        except Exception:  # noqa: BLE001
            pass
        self._emit("proactive.evaluated", {**summary, "session_id": session.id,
                                           "model": result["model"].get("adapter"),
                                           "provider": result["model"].get("provider")})
        return result

    def _observer_on_burst_start(self, session, state: LiveProactiveState, now: float) -> None:
        user_init = bool(state.burst_user_spoke)
        text = ""
        pending = state.pending_check
        if pending:
            expect = pending.get("expect")
            scenario = _find_scenario(pending["scenario_id"]) if pending.get("scenario_id") else None
            checkpoint = None
            if scenario and pending.get("checkpoint_id"):
                try:
                    checkpoint = _find_checkpoint(scenario, pending["checkpoint_id"])
                except KeyError:
                    checkpoint = None
            if expect == "speak":
                if user_init:
                    return  # direct user interaction has priority; keep waiting for a proactive burst
                text = state.burst_text.strip() or "（双工模型正在语音输出）"
                parsed = self._parsed_speak(
                    scenario, checkpoint, text,
                    ["双工模型在实时双工中主动开口（文本 / 语音来自同一双工会话）",
                     f"触发：{TRIGGER_LABELS.get(pending.get('trigger'), pending.get('trigger'))}"],
                    "双工模型自身侦测到场景并主动开口")
                self._observer_complete(session, state, now, scenario=scenario, checkpoint=checkpoint,
                                        trigger=pending.get("trigger") or "manual_cue", parsed=parsed)
                return
            if expect == "reply":
                if not user_init and not (
                        state.last_voiced_onset_at and (now - state.last_voiced_onset_at) <= USER_REPLY_WINDOW + 1.0):
                    return
                text = state.burst_text.strip() or "（双工模型正在语音回应）"
                parsed = self._parsed_reply(
                    scenario, text,
                    ["用户开口后双工模型在观察窗内回应（用户优先交互）",
                     f"触发：{TRIGGER_LABELS.get(pending.get('trigger'), pending.get('trigger'))}"],
                    "双工模型在用户主动交互后优先回应")
                self._observer_complete(session, state, now, scenario=scenario, checkpoint=checkpoint,
                                        trigger=pending.get("trigger") or "user_speech", parsed=parsed)
                return
            if expect in {"quiet", "sleep"}:
                if user_init:
                    return  # user directly spoke; replying to the user is allowed (priority)
                text = state.burst_text.strip() or "（双工模型主动开口）"
                parsed = self._parsed_early_speak(
                    scenario, text,
                    ["观察窗内双工模型主动开口（预期应保持安静）",
                     f"触发：{TRIGGER_LABELS.get(pending.get('trigger'), pending.get('trigger'))}"])
                self._observer_complete(session, state, now, scenario=scenario, checkpoint=checkpoint,
                                        trigger=pending.get("trigger") or "manual_cue", parsed=parsed)
                return
            return
        # no pending check: classify unsolicited proactive speech against the selected scenario
        if user_init or not state.auto:
            return
        scenario = _find_scenario(state.scenario_id) if state.scenario_id else None
        checkpoint = self._current_checkpoint(scenario, state, now) if scenario else None
        if scenario is None:
            parsed = {
                "detected": True, "behavior": "proactive", "behavior_raw": "proactive", "confidence": 1.0,
                "proactive": True, "action": "speak", "action_raw": "speak",
                "evidence": ["双工模型主动开口（自由观察）"], "resolved_reference": "", "plan_steps": [],
                "memory_updates": [], "utterance": state.burst_text.strip()[:600],
                "reason": "双工模型在实时双工中主动开口",
            }
            self._observer_complete(session, state, now, scenario=None, checkpoint=None,
                                    trigger="proactive_speech", parsed=parsed)
            return
        if scenario["id"] not in {"act1_presence_wake", "act3_screen_stall"}:
            return
        text = state.burst_text.strip() or "（双工模型正在语音输出）"
        still = state.still_seconds(now)
        threshold = float(state.still_threshold_seconds or 420)
        if scenario["id"] == "act3_screen_stall" and still < threshold:
            parsed = self._parsed_early_speak(
                scenario, text,
                [f"画面仅静止 {still:.0f}s（阈值 {threshold:.0f}s），双工模型提前主动开口"])
        else:
            parsed = self._parsed_speak(
                scenario, checkpoint, text,
                ["双工模型在实时双工中主动开口（文本 / 语音来自同一双工会话）",
                 f"画面静止 {still:.0f}s / 阈值 {threshold:.0f}s"],
                "双工模型自身侦测到场景并主动开口")
        self._observer_complete(session, state, now, scenario=scenario, checkpoint=checkpoint,
                                trigger="proactive_speech", parsed=parsed)

    def _observer_on_user_speech(self, session, state: LiveProactiveState, now: float, speaking_now: bool) -> None:
        if not state.scenario_id:
            return
        if state.scenario_id not in {"act2_barge_in_coffee", "act4_deictic_redaction"}:
            return
        scenario = _find_scenario(state.scenario_id)
        pending = state.pending_check
        if pending and pending.get("expect") == "reply" and (now - pending.get("started_at", 0.0)) < state.wait_timeout_seconds:
            return
        checkpoint = (scenario.get("checkpoints") or [None])[0]
        self._start_check(session, state, now, scenario=scenario, checkpoint=checkpoint,
                          trigger="barge_in" if speaking_now else "user_speech", force=True)

    def _observer_on_still(self, session, state: LiveProactiveState, now: float, still_trigger: str) -> None:
        if state.scenario_id != "act3_screen_stall":
            return
        scenario = _find_scenario("act3_screen_stall")
        checkpoints = scenario.get("checkpoints") or []
        if len(checkpoints) < 2:
            return
        if still_trigger == "still_watch":
            self._start_check(session, state, now, scenario=scenario, checkpoint=checkpoints[0],
                              trigger="still_watch", force=False)
        elif still_trigger == "still_threshold":
            self._start_check(session, state, now, scenario=scenario, checkpoint=checkpoints[1],
                              trigger="still_threshold", force=False)

    def _observer_tick(self, session, state: LiveProactiveState, now: float) -> None:
        self._observer_finalize_burst(state, now)
        pending = state.pending_check
        if not pending or now < pending.get("deadline", 0.0):
            return
        scenario = _find_scenario(pending["scenario_id"]) if pending.get("scenario_id") else None
        checkpoint = None
        if scenario and pending.get("checkpoint_id"):
            try:
                checkpoint = _find_checkpoint(scenario, pending["checkpoint_id"])
            except KeyError:
                checkpoint = None
        expect = pending.get("expect")
        trigger = pending.get("trigger") or "manual_cue"
        if expect in {"speak", "reply"}:
            parsed = self._parsed_timeout(
                scenario, expect,
                [f"观察窗 {state.wait_timeout_seconds:.0f}s 内未见双工模型对应输出",
                 f"触发：{TRIGGER_LABELS.get(trigger, trigger)}"])
            self._observer_complete(session, state, now, scenario=scenario, checkpoint=checkpoint,
                                    trigger=trigger, parsed=parsed)
            return
        parsed = self._parsed_quiet(scenario)
        self._observer_complete(session, state, now, scenario=scenario, checkpoint=checkpoint,
                                trigger=("quiet_observed" if expect in {"quiet", "sleep", "any"} else trigger),
                                parsed=parsed)


