"""Agent orchestrator: perception -> model -> parser -> policy -> speech -> memory."""
from __future__ import annotations

import json
import math
import queue
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from .config import (
    maintenance_config,
    public_memory_config,
    public_model_config,
    resolve_db_path,
    retrieval_config,
    vector_store_config,
)
from .embeddings import build_embedding
from .memory import MEMORY_TYPE_LABELS, MemoryStore, empty_working, loads, new_id, now_iso
from .memory_service import MemoryBackendError, MemoryModule
from .model_adapters import GenerationCancelled, build_adapters
from .prompts import build_offline_messages, build_realtime_messages
from .protocol import StreamProtocolParser

SOURCE_LABELS = {
    "camera": "摄像头",
    "screen": "屏幕",
    "audio": "麦克风",
    "system": "系统",
    "chat": "对话",
}
MAX_MESSAGE_CHARS = 2000


class EventHub:
    """In-process pub/sub for SSE subscribers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue] = set()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=500)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    def publish(self, event: dict) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(event)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except (queue.Empty, queue.Full):
                    pass

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)


def _short(text: str, limit: int = 80) -> str:
    text = str(text or "").replace("\r", " ").replace("\n", " ").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _safe_messages(messages: list[dict]) -> list[dict]:
    """Copy messages for trace storage, replacing inline image payloads."""
    safe = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    url = str((part.get("image_url") or {}).get("url", ""))
                    parts.append({"type": "image_url", "image_url": {"url": f"<inline image, {len(url)} chars>"}})
                else:
                    parts.append(part)
            safe.append({**message, "content": parts})
        else:
            safe.append(dict(message))
    return safe


class CompanionService:
    def __init__(self, config: dict, db_path: str | Path | None = None, seed: bool = True,
                 create_fresh_session: bool = True, hub: EventHub | None = None):
        self.config = config
        self.hub = hub or EventHub()
        self.embedding = build_embedding(config)
        self.realtime_adapter, self.offline_adapter = build_adapters(config)
        target_db = Path(db_path) if db_path else resolve_db_path(config)
        self.store = MemoryStore(
            target_db, self.embedding, seed=seed,
            retrieval=retrieval_config(config),
            vector_store=vector_store_config(config),
            maintenance=maintenance_config(config),
        )
        self.memory = MemoryModule(self.store, self.embedding, self.offline_adapter, config)
        self.turn_lock = threading.RLock()
        self._active_lock = threading.Lock()
        self._generating = False
        self.cancel_event = threading.Event()
        self.settings = self._load_settings()
        if create_fresh_session:
            session = self.store.create_session("实时会话")
        else:
            session = self.store.ensure_session("实时会话")
        self.session_id = session["id"]

    # --------------------------------------------------------------- settings
    def _default_settings(self) -> dict:
        agent = self.config.get("agent", {})
        return {
            "quiet_mode": bool(agent.get("quiet_mode", False)),
            "cooldown_seconds": float(agent.get("cooldown_seconds", 35)),
            "min_confidence": float(agent.get("min_confidence", 0.55)),
        }

    def _load_settings(self) -> dict:
        defaults = self._default_settings()
        stored = loads(self.store.get_meta("runtime_settings"), {})
        if isinstance(stored, dict):
            for key in defaults:
                if key in stored:
                    defaults[key] = stored[key]
        defaults["quiet_mode"] = bool(defaults["quiet_mode"])
        defaults["cooldown_seconds"] = max(0.0, min(600.0, float(defaults["cooldown_seconds"])))
        defaults["min_confidence"] = max(0.3, min(1.0, float(defaults["min_confidence"])))
        return defaults

    def _save_settings(self) -> None:
        self.store.set_meta("runtime_settings", json.dumps(self.settings, ensure_ascii=False))

    def update_settings(self, data: dict) -> dict:
        if "quiet_mode" in data:
            self.settings["quiet_mode"] = bool(data["quiet_mode"])
        if "cooldown_seconds" in data:
            try:
                value = float(data["cooldown_seconds"])
            except (TypeError, ValueError) as exc:
                raise ValueError("cooldown_seconds 必须是数字") from exc
            if not math.isfinite(value):
                raise ValueError("cooldown_seconds 必须是有限数字")
            self.settings["cooldown_seconds"] = max(0.0, min(600.0, value))
        if "min_confidence" in data:
            try:
                value = float(data["min_confidence"])
            except (TypeError, ValueError) as exc:
                raise ValueError("min_confidence 必须是数字") from exc
            if not math.isfinite(value):
                raise ValueError("min_confidence 必须是有限数字")
            self.settings["min_confidence"] = max(0.3, min(1.0, value))
        self._save_settings()
        self._publish("settings.updated", {"settings": dict(self.settings)})
        return dict(self.settings)

    # ---------------------------------------------------------------- helpers
    def _emit(self, type_: str, data: dict) -> None:
        event = {"seq": 0, "session_id": self.session_id, "ts": now_iso(), "type": type_, "data": data}
        self.hub.publish(event)

    def _publish(self, type_: str, data: dict) -> dict:
        event = self.store.add_feed(self.session_id, type_, data)
        self.hub.publish(event)
        return event

    def _stage(self, stage: str, state: str, label: str = "") -> None:
        self._emit("stage", {"stage": stage, "state": state, "label": label})

    def _set_generating(self, value: bool) -> None:
        with self._active_lock:
            self._generating = bool(value)

    def is_generating(self) -> bool:
        with self._active_lock:
            return self._generating

    def _time_period(self) -> str:
        hour = datetime.now().hour
        if hour < 5:
            return "夜深了"
        if hour < 11:
            return "早上好"
        if hour < 14:
            return "中午好"
        if hour < 18:
            return "下午好"
        return "晚上好"

    @staticmethod
    def _compact_working(working: dict) -> dict:
        focus = working.get("focus") or {}
        return {
            "scene": working.get("scene", ""),
            "presence": working.get("presence", "unknown"),
            "focus": {
                "app": focus.get("app", ""),
                "task": focus.get("task", ""),
                "page_switches": focus.get("page_switches", 0),
                "since": focus.get("since"),
            },
            "active_goal": working.get("active_goal", ""),
            "open_loops": working.get("open_loops", []),
            "last_user_message": working.get("last_user_message", ""),
            "active_triggers": working.get("active_triggers", {}),
            "recent_events": working.get("recent_events", [])[-8:],
            "recent_turns": working.get("recent_turns", [])[-8:],
        }

    def _working_limits(self) -> tuple[int, int]:
        agent = self.config.get("agent", {})
        return (
            max(2, int(agent.get("max_working_turns", 16))),
            max(5, int(agent.get("max_working_events", 30))),
        )

    def _add_working_turn(self, wm: dict, role: str, text: str, kind: str, turn_id: str, ts: str) -> None:
        max_turns, _ = self._working_limits()
        wm.setdefault("recent_turns", []).append({
            "id": turn_id, "role": role, "text": text, "kind": kind, "ts": ts,
        })
        wm["recent_turns"] = wm["recent_turns"][-max_turns:]

    def _add_loop(self, wm: dict, text: str) -> None:
        text = str(text or "").strip()
        if not text:
            return
        loops = wm.setdefault("open_loops", [])
        if text not in loops:
            loops.append(text)
        wm["open_loops"] = loops[-8:]

    def _update_user_notes(self, wm: dict, text: str) -> None:
        if not text:
            return
        wm["last_user_message"] = text
        wm["mood"] = "attentive"
        if re.search(r"(下午)?\s*(两点|2点|14[:：]00|14点).{0,12}(会|开会)", text) or "项目会" in text:
            self._add_loop(wm, "下午两点项目会：整理进度与汇报重点")
        if "竞品" in text:
            self._add_loop(wm, "补充竞品分析对比")
            if wm.get("active_goal"):
                if "竞品" not in wm["active_goal"]:
                    wm["active_goal"] += " + 竞品分析"
            else:
                wm["active_goal"] = "补充竞品分析"
        focus = wm.get("focus") or {}
        scope_text = "\n".join([
            text, wm.get("active_goal", ""), focus.get("task", ""), focus.get("app", ""),
        ])
        if (re.search(r"ppt|方案|页面", scope_text, re.I)
                and re.search(r"乱|重新|梳理|组织|怎么改", text)):
            self._add_loop(wm, "梳理当前 PPT 页面逻辑")

    def _apply_event_to_working(self, wm: dict, event: dict, user_text: str = "") -> None:
        source = event["source"]
        kind = event["kind"]
        label = event["label"]
        payload = event.get("payload") or {}
        stamp = event["ts"]
        _, max_events = self._working_limits()
        recent = wm.setdefault("recent_events", [])
        recent.append({
            "id": event["id"], "ts": stamp, "source": source, "kind": kind, "label": label,
        })
        wm["recent_events"] = recent[-max_events:]
        focus = wm.setdefault("focus", empty_working()["focus"])

        if source == "camera":
            if kind == "presence_enter":
                was_away = wm.get("presence") == "away"
                wm["presence"] = "present"
                wm["scene"] = "用户回到桌前，准备继续刚才的工作" if was_away else label
                wm["mood"] = "calm"
            elif kind == "presence_leave":
                wm["presence"] = "away"
                wm["scene"] = "用户离开电脑，智能体保持安静"
                wm["mood"] = "quiet"
            else:
                wm["scene"] = label
        elif source == "screen":
            if kind == "app_focus":
                app = str(payload.get("app") or label)
                task = str(payload.get("task") or "")
                old_app = focus.get("app") or ""
                focus["app"] = app
                if task:
                    focus["task"] = task
                    wm["active_goal"] = task
                    if re.search(r"方案|ppt", task, re.I):
                        self._add_loop(wm, "完善项目方案 PPT")
                if old_app != app or not focus.get("since"):
                    focus["since"] = stamp
                    focus["page_switches"] = 0
                    focus["page_switch_window"] = []
                wm["scene"] = label
            elif kind == "page_switch":
                now = time.time()
                if payload.get("app"):
                    focus["app"] = str(payload["app"])
                if payload.get("task"):
                    focus["task"] = str(payload["task"])
                    if not wm.get("active_goal"):
                        wm["active_goal"] = focus["task"]
                if not focus.get("app"):
                    focus["app"] = "当前应用"
                window = []
                for item in focus.get("page_switch_window", []):
                    try:
                        ts = float(item)
                    except (TypeError, ValueError):
                        continue
                    if now - ts < 180:
                        window.append(ts)
                window.append(now)
                focus["page_switch_window"] = window[-12:]
                focus["page_switches"] = len(focus["page_switch_window"])
                wm["scene"] = f"{focus['app']}：近 3 分钟反复切换页面 {focus['page_switches']} 次"
            else:
                wm["scene"] = label
        elif source == "system":
            wm["scene"] = label
        elif source in {"audio", "chat"}:
            if kind in {"utterance", "message"}:
                text = user_text or label
                wm["scene"] = f"用户对智能体说：{_short(text, 40)}"
                self._update_user_notes(wm, text)
            else:
                wm["scene"] = label
        else:
            wm["scene"] = label
        wm["updated_at"] = now_iso()

    # ------------------------------------------------------------- policies
    def _evaluate_trigger(self, trigger: dict, wm: dict, direct: bool) -> tuple[bool, str, int]:
        if direct or trigger.get("type") == "reply":
            return True, "用户直接发言，直接回应", 0
        confidence = float(trigger.get("confidence", 0.0))
        urgency = float(trigger.get("urgency", 0.0))
        if confidence < float(self.settings["min_confidence"]):
            return False, f"置信度 {confidence:.0%} 低于阈值 {float(self.settings['min_confidence']):.0%}", 0
        if self.settings.get("quiet_mode") and urgency < 0.9:
            return False, "安静模式开启，非紧急提醒不打扰", 0
        cooldown = float(self.settings.get("cooldown_seconds", 35))
        last = 0.0
        try:
            last = float((wm.get("active_triggers") or {}).get(trigger.get("intent"), 0.0))
        except (TypeError, ValueError):
            last = 0.0
        now = time.time()
        if last > 0 and now - last < cooldown and urgency < 0.9:
            remaining = max(1, int(math.ceil(cooldown - (now - last))))
            return False, f"同类提醒冷却中（还剩 {remaining} 秒）", remaining
        return True, "满足置信度与防打扰规则", 0

    # -------------------------------------------------------------- trace IO
    def _trace_summary(self, trace: dict) -> dict:
        keys = ("id", "ts", "kind", "mode", "adapter", "model", "endpoint", "status",
                "latency_ms", "ttft_ms", "error", "meta")
        return {key: trace.get(key) for key in keys}

    def _publish_trace_done(self, trace: dict) -> None:
        self._emit("trace.done", {"trace": trace})

    def _generate_stream(self, kind: str, adapter, messages: list[dict], context: dict,
                         trace_request: dict, turn_id: str, event_callback=None,
                         use_parser: bool = True, meta_extra: dict | None = None) -> dict:
        trace_id = new_id("tr")
        start = time.perf_counter()
        trace = {
            "id": trace_id,
            "ts": now_iso(),
            "kind": kind,
            "mode": getattr(adapter, "mode", "unknown"),
            "adapter": getattr(adapter, "adapter_name", adapter.__class__.__name__),
            "model": getattr(adapter, "model", "unknown"),
            "endpoint": getattr(adapter, "endpoint", ""),
            "status": "streaming",
            "latency_ms": None,
            "ttft_ms": None,
            "request": trace_request,
            "response": {"raw": "", "events": []},
            "meta": {"turn_id": turn_id, "label": trace_request.get("label", ""), "chunk_count": 0},
            "error": None,
        }
        if meta_extra:
            trace["meta"].update(meta_extra)
        self.store.save_trace(trace)
        self._emit("trace.started", {"trace": self._trace_summary(trace)})

        raw_parts: list[str] = []
        events: list[dict] = []
        parser = StreamProtocolParser() if use_parser else None
        first_chunk_at = None
        chunk_count = 0
        status = "complete"
        error = None
        try:
            for chunk in adapter.stream(messages, context, self.cancel_event):
                if self.cancel_event.is_set():
                    raise GenerationCancelled()
                if not chunk:
                    continue
                if first_chunk_at is None:
                    first_chunk_at = time.perf_counter()
                chunk_count += 1
                raw_parts.append(chunk)
                if parser is not None:
                    new_events = parser.feed(chunk)
                    if new_events:
                        events.extend(new_events)
                        if event_callback:
                            event_callback(new_events)
            if parser is not None:
                tail = parser.finish()
                if tail:
                    events.extend(tail)
                    if event_callback:
                        event_callback(tail)
            if self.cancel_event.is_set():
                raise GenerationCancelled()
            if not "".join(raw_parts).strip():
                raise RuntimeError("模型返回了空响应")
        except GenerationCancelled:
            status = "cancelled"
        except Exception as exc:  # noqa: BLE001 - adapters may raise many transport errors
            status = "error"
            error = f"{type(exc).__name__}: {exc}"
        ended = time.perf_counter()
        raw = "".join(raw_parts)
        trace["status"] = status
        trace["latency_ms"] = round((ended - start) * 1000, 1)
        trace["ttft_ms"] = round((first_chunk_at - start) * 1000, 1) if first_chunk_at else None
        trace["error"] = error
        trace["response"] = {"raw": raw, "events": events}
        trace["meta"].update({
            "chunk_count": chunk_count,
            "event_count": len(events),
            "raw_chars": len(raw),
        })
        self.store.save_trace(trace)
        return {"trace": trace, "raw": raw, "events": events, "status": status, "error": error}

    # ---------------------------------------------------------- turn logic
    def _new_tx(self, turn_id: str, wm: dict, direct: bool, event_id: int | None,
                origin: str) -> dict:
        return {
            "turn_id": turn_id,
            "wm": wm,
            "direct": direct,
            "event_id": event_id,
            "origin": origin,
            "decisions": [],
            "speech_allowed": False,
            "current_trigger": None,
            "speech_kind": "reply" if direct else "proactive",
            "speech_parts": [],
            "speech_started": False,
            "listen_reasons": [],
            "tone": "warm",
            "parse_stage_sent": False,
        }

    def _consume_protocol_events(self, events: list[dict], tx: dict) -> None:
        if not tx["parse_stage_sent"]:
            tx["parse_stage_sent"] = True
            self._stage("parse", "active", "解析模型触发提示与语言分片")
        wm = tx["wm"]

        def handle_trigger(trigger: dict) -> None:
            allowed, reason, remaining = self._evaluate_trigger(trigger, wm, tx["direct"])
            decision = {
                "trigger": trigger, "allowed": allowed, "reason": reason,
                "remaining": remaining, "ts": now_iso(),
            }
            tx["decisions"].append(decision)
            if allowed:
                wm.setdefault("active_triggers", {})[trigger["intent"]] = time.time()
                if tx["current_trigger"] is None:
                    tx["speech_allowed"] = True
                    tx["current_trigger"] = trigger
                    tx["speech_kind"] = "reply" if (tx["direct"] or trigger["type"] == "reply") else "proactive"
                self._publish("trigger.fired", {
                    "turn_id": tx["turn_id"], "event_id": tx["event_id"],
                    "trigger": trigger, "decision": decision,
                })
                self._stage("policy", "done", f"放行 {trigger['intent']} · 置信度 {trigger['confidence']:.0%}")
            else:
                self._publish("decision.suppressed", {
                    "turn_id": tx["turn_id"], "event_id": tx["event_id"],
                    "trigger": trigger, "decision": decision, "reason": reason,
                })
                self._stage("policy", "done", f"抑制 {trigger['intent']} · {reason}")

        for event in events:
            kind = event.get("kind")
            if kind == "trigger":
                handle_trigger(event["trigger"])
            elif kind == "speak_start":
                tx["tone"] = event.get("tone") or "warm"
            elif kind == "speech_delta":
                if not tx["decisions"]:
                    fallback = {
                        "type": "reply" if tx["direct"] else "proactive",
                        "intent": "chat_reply" if tx["direct"] else "unclassified",
                        "confidence": 0.8 if tx["direct"] else 0.7,
                        "urgency": 0.5,
                        "reason": "模型输出未带触发标签，按普通语言输出处理",
                    }
                    handle_trigger(fallback)
                text = event.get("text", "")
                if tx["speech_allowed"] and text:
                    if not tx["speech_started"]:
                        tx["speech_started"] = True
                        self._stage("speak", "active", "流式语言输出")
                    tx["speech_parts"].append(text)
                    self._publish("speech.delta", {
                        "turn_id": tx["turn_id"], "text": text, "kind": tx["speech_kind"],
                    })
            elif kind == "listen":
                reason = event.get("reason") or ""
                tx["listen_reasons"].append(reason)
                if not tx["speech_allowed"]:
                    self._publish("model.listen", {
                        "turn_id": tx["turn_id"], "event_id": tx["event_id"], "reason": reason,
                    })

    def _finalize_turn(self, tx: dict, result: dict) -> dict:
        wm = tx["wm"]
        trace = result["trace"]
        status = result["status"]
        speech = "".join(tx["speech_parts"]).strip()
        if status == "cancelled":
            outcome = "cancelled"
        elif status == "error":
            outcome = "error"
        elif tx["speech_allowed"] and speech:
            outcome = "speak"
        elif tx["decisions"] and not tx["speech_allowed"]:
            outcome = "suppressed"
        else:
            outcome = "listen"
            if not tx["listen_reasons"]:
                tx["listen_reasons"].append("模型没有生成本轮语言输出")

        if status in {"cancelled", "error"} and tx["speech_started"]:
            self._publish("speech.done", {
                "turn_id": tx["turn_id"], "text": speech,
                "cancelled": status == "cancelled", "error": status == "error",
                "kind": tx["speech_kind"],
            })

        if outcome == "speak":
            stamp = now_iso()
            meta = {
                "trace_id": trace["id"],
                "trigger": tx["current_trigger"],
                "event_id": tx["event_id"],
                "tone": tx["tone"],
                "outcome": "speak",
            }
            self.store.add_turn(
                tx["turn_id"], self.session_id, "assistant", speech,
                tx["speech_kind"], meta=meta, ts=stamp,
            )
            self._add_working_turn(wm, "assistant", speech, tx["speech_kind"], tx["turn_id"], stamp)
            self._publish("speech.done", {
                "turn_id": tx["turn_id"], "text": speech, "cancelled": False,
                "error": False, "kind": tx["speech_kind"], "trigger": tx["current_trigger"],
                "trace_id": trace["id"], "tone": tx["tone"], "ts": stamp,
            })

        outcome_payload = {
            "turn_id": tx["turn_id"], "event_id": tx["event_id"], "outcome": outcome,
            "speech": speech if outcome == "speak" else "",
            "trace_id": trace["id"], "trigger": tx["current_trigger"],
            "decisions": tx["decisions"], "listen_reasons": tx["listen_reasons"],
            "direct": tx["direct"], "status": status,
        }
        trace["meta"].update({
            "outcome": outcome,
            "intent": (tx["current_trigger"] or {}).get("intent") or ("listen" if outcome == "listen" else outcome),
            "speech": speech if outcome == "speak" else "",
            "speech_kind": tx["speech_kind"] if outcome == "speak" else "",
            "trigger": tx["current_trigger"],
            "decisions": tx["decisions"],
            "event_id": tx["event_id"],
        })
        self.store.save_trace(trace)

        if tx["event_id"] is not None:
            suppressed_reason = next(
                (decision["reason"] for decision in tx["decisions"] if not decision["allowed"]), "",
            )
            listen_reason = tx["listen_reasons"][0] if tx["listen_reasons"] else ""
            self.store.set_event_outcome(tx["event_id"], {
                "outcome": outcome, "trace_id": trace["id"],
                "intent": trace["meta"].get("intent"), "speech": speech if outcome == "speak" else "",
                "listen_reason": listen_reason, "gate_reason": suppressed_reason,
                "trigger": tx["current_trigger"],
            })

        wm["updated_at"] = now_iso()
        self.store.save_working(self.session_id, wm)
        self._publish("wm.updated", {"working_memory": wm})
        self._publish_trace_done(trace)
        self._publish("turn.done", outcome_payload)
        self._publish("stats.updated", {"stats": self.store.stats(self.session_id)})
        self._stage("complete", "done", outcome)
        return outcome_payload

    @staticmethod
    def _safe_event(event: dict) -> dict:
        safe = dict(event)
        payload = dict(event.get("payload") or {})
        for key in ("image_url", "image_data_url"):
            if key in payload:
                payload[key] = f"<inline image, {len(str(payload[key]))} chars>"
        safe["payload"] = payload
        return safe

    def _retrieve(self, query: str) -> list[dict]:
        configured = self.memory.retrieval_cfg.get("top_k")
        fallback = self.config.get("agent", {}).get("retrieve_top_k", 4)
        top_k = max(1, int(configured if configured is not None else fallback))
        try:
            return self.memory.retrieve(query, top_k=top_k, record_access=True)
        except MemoryBackendError as exc:  # embedding failure should not kill a live turn
            self._emit("warning", {"message": f"长期记忆检索失败，本轮跳过记忆注入：{exc}"})
            return []

    # --------------------------------------------------------------- public
    def interrupt(self) -> dict:
        if self.is_generating():
            self.cancel_event.set()
            self._emit("interrupt.requested", {"ts": now_iso()})
            return {"interrupted": True}
        return {"interrupted": False}

    def observe_event(self, data: dict) -> dict:
        source = str(data.get("source") or "system").strip().lower()[:24] or "system"
        kind = str(data.get("kind") or "event").strip().lower()[:48] or "event"
        label = str(data.get("label") or "").strip()[:300]
        payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
        if not label:
            raise ValueError("label 不能为空")
        self._stage("perceive", "active", label)
        with self.turn_lock:
            self.cancel_event.clear()
            self._set_generating(True)
            try:
                return self._observe_locked(source, kind, label, payload)
            finally:
                self._set_generating(False)

    def _observe_locked(self, source: str, kind: str, label: str, payload: dict) -> dict:
        event = self.store.add_perception(self.session_id, source, kind, label, payload)
        self._publish("perception.received", {"event": event})
        wm = self.store.get_working(self.session_id)
        presence_before = wm.get("presence", "unknown")
        direct = source in {"audio", "chat"} and kind in {"utterance", "message"}
        user_message = str(payload.get("text") or label) if direct else ""
        self._apply_event_to_working(wm, event, user_text=user_message)

        if direct:
            user_turn_id = new_id("u")
            self.store.add_turn(user_turn_id, self.session_id, "user", user_message,
                                "voice" if source == "audio" else "dialogue",
                                meta={"event_id": event["id"]})
            self._add_working_turn(wm, "user", user_message,
                                   "voice" if source == "audio" else "dialogue", user_turn_id, event["ts"])
        self.store.save_working(self.session_id, wm)
        if direct:
            self._publish("user.message", {
                "turn_id": user_turn_id, "text": user_message,
                "source": "voice" if source == "audio" else "chat", "kind": "voice" if source == "audio" else "dialogue",
                "event_id": event["id"],
            })

        focus = wm.get("focus") or {}
        # Small, explicit query expansions for two recurring situations so that
        # procedural task memories / break habits are not drowned out by generic
        # "user" tokens under short perception labels.
        query_parts = [
            label, user_message, wm.get("active_goal", ""), focus.get("task", ""),
            focus.get("app", ""), "用户",
        ]
        if source == "camera" and kind == "presence_enter":
            query_parts.extend(["今天要做的事", "未完成任务", "工作进度", "任务"])
        elif kind in {"long_idle", "focus_timeout", "inactivity"}:
            query_parts.extend(["连续专注", "休息", "习惯"])
        query = " ".join(part for part in query_parts if part)
        memories = self._retrieve(query)
        messages, prompt_meta = build_realtime_messages(
            self.config, event, wm, memories, user_message, audio_utterance=direct,
        )
        context = {
            "channel_action": "chat" if direct else "observe",
            "event": event, "working_memory": wm, "memories": memories,
            "user_message": user_message, "presence_before": presence_before,
            "time_period": self._time_period(),
        }
        trace_request = {
            "label": label,
            "messages": _safe_messages(messages),
            "event": self._safe_event(event),
            "working_memory": self._compact_working(wm),
            "retrieved_memories": [
                {
                    "id": m["id"], "type": m["type"], "type_label": m.get("type_label"),
                    "key": m.get("key", ""), "content": m["content"],
                    "score": m.get("score"), "cosine": m.get("cosine"),
                }
                for m in memories
            ],
            "memory_backend": self.memory.embedding_info(),
            "prompt_meta": prompt_meta,
        }
        assistant_turn_id = new_id("t")
        tx = self._new_tx(assistant_turn_id, wm, direct, event["id"], "observe")
        self._stage("model", "active", "实时流式模型调用")
        result = self._generate_stream(
            "realtime", self.realtime_adapter, messages, context, trace_request,
            assistant_turn_id, event_callback=lambda evs: self._consume_protocol_events(evs, tx),
            use_parser=True, meta_extra={"channel": "observe", "source": source},
        )
        outcome_payload = self._finalize_turn(tx, result)
        return {
            **outcome_payload,
            "event": event,
            "trace": self._trace_summary(result["trace"]),
            "working_memory": wm,
        }

    def chat(self, message: str) -> dict:
        message = str(message or "").strip()
        if not message:
            raise ValueError("消息不能为空")
        if len(message) > MAX_MESSAGE_CHARS:
            raise ValueError(f"消息不能超过 {MAX_MESSAGE_CHARS} 字")
        self.interrupt()
        self._stage("perceive", "active", "收到用户消息")
        with self.turn_lock:
            self.cancel_event.clear()
            self._set_generating(True)
            try:
                return self._chat_locked(message)
            finally:
                self._set_generating(False)

    def _chat_locked(self, message: str) -> dict:
        label = f"用户说：{_short(message, 80)}"
        event = self.store.add_perception(self.session_id, "chat", "utterance", label, {"text": message})
        self._publish("perception.received", {"event": event})
        wm = self.store.get_working(self.session_id)
        presence_before = wm.get("presence", "unknown")
        self._apply_event_to_working(wm, event, user_text=message)
        user_turn_id = new_id("u")
        self.store.add_turn(user_turn_id, self.session_id, "user", message, "dialogue",
                            meta={"event_id": event["id"]})
        self._add_working_turn(wm, "user", message, "dialogue", user_turn_id, event["ts"])
        self.store.save_working(self.session_id, wm)
        self._publish("user.message", {
            "turn_id": user_turn_id, "text": message, "source": "chat",
            "kind": "dialogue", "event_id": event["id"],
        })

        focus = wm.get("focus") or {}
        query = " ".join(part for part in [
            message, wm.get("active_goal", ""), focus.get("task", ""), focus.get("app", ""), "用户",
        ] if part)
        memories = self._retrieve(query)
        messages, prompt_meta = build_realtime_messages(
            self.config, event, wm, memories, message, audio_utterance=True,
        )
        context = {
            "channel_action": "chat", "event": event, "working_memory": wm,
            "memories": memories, "user_message": message,
            "presence_before": presence_before, "time_period": self._time_period(),
        }
        trace_request = {
            "label": label,
            "messages": _safe_messages(messages),
            "event": self._safe_event(event),
            "working_memory": self._compact_working(wm),
            "retrieved_memories": [
                {
                    "id": m["id"], "type": m["type"], "type_label": m.get("type_label"),
                    "key": m.get("key", ""), "content": m["content"],
                    "score": m.get("score"), "cosine": m.get("cosine"),
                }
                for m in memories
            ],
            "memory_backend": self.memory.embedding_info(),
            "prompt_meta": prompt_meta,
        }
        assistant_turn_id = new_id("t")
        tx = self._new_tx(assistant_turn_id, wm, True, event["id"], "chat")
        self._stage("model", "active", "实时流式模型调用")
        result = self._generate_stream(
            "realtime", self.realtime_adapter, messages, context, trace_request,
            assistant_turn_id, event_callback=lambda evs: self._consume_protocol_events(evs, tx),
            use_parser=True, meta_extra={"channel": "chat", "source": "chat"},
        )
        outcome_payload = self._finalize_turn(tx, result)
        return {
            **outcome_payload,
            "event": event,
            "trace": self._trace_summary(result["trace"]),
            "working_memory": wm,
        }

    @staticmethod
    def _parse_offline_ops(raw: str) -> list[dict]:
        # Kept as a thin compatibility wrapper; parsing lives in the memory module.
        return MemoryModule.parse_extraction(raw)

    def consolidate(self) -> dict:
        self.interrupt()
        with self.turn_lock:
            self.cancel_event.clear()
            self._set_generating(True)
            try:
                return self._consolidate_locked()
            finally:
                self._set_generating(False)

    def _consolidate_locked(self) -> dict:
        wm = self.store.get_working(self.session_id)
        turns = self.store.get_turns(self.session_id, limit=80)
        existing = self.store.get_memories(limit=300)
        messages, offline_meta = build_offline_messages(self.config, turns, wm, existing)
        context = {
            "channel_action": "offline", "dialogue": turns, "working_memory": wm,
            "existing": [
                {"type": m["type"], "key": m["key"], "content": m["content"]}
                for m in existing
            ],
            "date_iso": datetime.now().strftime("%Y-%m-%d"),
        }
        trace_request = {
            "label": "离线记忆整理",
            "messages": _safe_messages(messages),
            "working_memory": self._compact_working(wm),
            "dialogue": [
                {"role": t["role"], "text": _short(t["text"], 300), "kind": t["kind"]}
                for t in turns[-30:]
            ],
            "memory_backend": self.memory.embedding_info(),
            "extraction_backend": self.memory.extraction_info(),
            "prompt_meta": offline_meta,
        }
        turn_id = new_id("off")
        self._stage("memory", "active", "离线记忆模型调用")
        result = self._generate_stream(
            "offline", self.offline_adapter, messages, context, trace_request, turn_id,
            event_callback=None, use_parser=False,
            meta_extra={"channel": "offline", "source": "memory"},
        )
        trace = result["trace"]
        raw = result["raw"]
        status = result["status"]
        operations: list[dict] = []
        applied: list[dict] = []
        parse_error = None
        summary = {"create": 0, "update": 0, "reinforce": 0, "delete": 0, "noop": 0, "error": 0}
        maintenance = {"enabled": False, "decayed": 0, "archived": [], "archived_count": 0}

        if status == "complete":
            try:
                operations = self.memory.parse_extraction(raw)
            except Exception as exc:  # noqa: BLE001
                parse_error = str(exc)
                trace["status"] = "parse_error"
                trace["error"] = f"JSON 解析失败: {parse_error}"
                self.store.save_trace(trace)

        if status == "complete" and not parse_error:
            summary, applied = self.memory.apply_operations(
                operations, self.session_id, trace["id"],
                source=f"offline:{trace['id']}",
                on_applied=lambda item: self._publish("memory.updated", item),
            )
            maintenance = self.memory.maintenance(session_id=self.session_id, trace_id=trace["id"])
            stamp = now_iso()
            wm["last_offline"] = {
                "ts": stamp, "trace_id": trace["id"], "summary": summary,
                "operation_count": len(operations), "maintenance": maintenance,
            }
            self.store.save_working(self.session_id, wm)

        outcome = "complete" if (status == "complete" and not parse_error) else (
            "parse_error" if parse_error else status
        )
        trace["meta"].update({
            "outcome": outcome,
            "operation_count": len(operations) if not parse_error else 0,
            "summary": summary,
            "maintenance": maintenance,
            "extraction_provider": self.memory.extraction_cfg.get("provider", "reuse_offline"),
            "embedding_signature": self.memory.embedding_info().get("signature", ""),
        })
        self.store.save_trace(trace)
        payload = {
            "trace_id": trace["id"], "status": trace["status"], "outcome": outcome,
            "operations": operations, "applied": applied, "summary": summary,
            "maintenance": maintenance, "error": trace.get("error"),
            "latency_ms": trace.get("latency_ms"),
        }
        self._publish("offline.done", payload)
        self._publish_trace_done(trace)
        self._publish("wm.updated", {"working_memory": wm})
        self._publish("stats.updated", {"stats": self.store.stats(self.session_id)})
        self._stage("complete", "done", f"离线整理 {outcome}")
        return payload

    # ------------------------------------------------------------ manual CRUD
    def create_memory(self, data: dict) -> dict:
        memory = self.store.create_memory(
            data, session_id=self.session_id, source="manual", reason="在记忆中心手动新增",
        )
        self._publish("memory.updated", {
            "action": "create", "memory": memory, "reason": "在记忆中心手动新增",
        })
        self._publish("stats.updated", {"stats": self.store.stats(self.session_id)})
        return memory

    def update_memory(self, memory_id: int, data: dict) -> dict:
        memory = self.store.update_memory(
            memory_id, data, session_id=self.session_id, reason="在记忆中心手动编辑",
        )
        self._publish("memory.updated", {
            "action": "update", "memory": memory, "reason": "在记忆中心手动编辑",
        })
        self._publish("stats.updated", {"stats": self.store.stats(self.session_id)})
        return memory

    def delete_memory(self, memory_id: int) -> dict:
        removed = self.store.delete_memory(memory_id, session_id=self.session_id, reason="在记忆中心手动删除")
        self._publish("memory.updated", {
            "action": "delete", "memory": None, "removed": removed,
            "reason": "在记忆中心手动删除",
        })
        self._publish("stats.updated", {"stats": self.store.stats(self.session_id)})
        return removed

    # ------------------------------------------------- memory module / downstream
    def get_memory_status(self) -> dict:
        return self.memory.status()

    def search_memory(self, query: str, top_k: int | None = None, type_: str | None = None,
                      include_context: bool = True, record_access: bool = True) -> dict:
        return self.memory.search(
            query, top_k=top_k, type_=type_, include_context=include_context, record_access=record_access,
        )

    def rebuild_memory_index(self, reason: str = "在开发控制台手动重建向量索引") -> dict:
        result = self.memory.reindex(reason=reason, session_id=self.session_id)
        self._publish("memory.updated", {
            "action": "reindex", "memory": None, "reason": reason, "result": result,
        })
        self._publish("stats.updated", {"stats": self.store.stats(self.session_id)})
        return result

    # ------------------------------------------------------- session control
    def new_session(self, title: str = "新会话") -> dict:
        self.interrupt()
        with self.turn_lock:
            self.cancel_event.clear()
            session = self.store.create_session(str(title or "新会话")[:60])
            self.session_id = session["id"]
            wm = self.store.get_working(self.session_id)
            self._publish("session.changed", {"session": session, "message": "已开启新会话，长期记忆完整保留"})
            self._publish("wm.updated", {"working_memory": wm})
            self._publish("stats.updated", {"stats": self.store.stats(self.session_id)})
            self._stage("complete", "done", "新会话")
            return {"session": session, "feed_seq": self.store.last_feed_seq()}

    def clear_working(self) -> dict:
        self.interrupt()
        with self.turn_lock:
            self.cancel_event.clear()
            wm = empty_working()
            wm["scene"] = "工作记忆已清空，等待新的感知信号"
            self.store.save_working(self.session_id, wm)
            self._publish("wm.updated", {"working_memory": wm})
            self._stage("memory", "done", "已清空当前工作记忆")
            return wm

    def reset_demo(self) -> dict:
        self.interrupt()
        with self.turn_lock:
            self.cancel_event.clear()
            session = self.store.reset(seed=True)
            self.session_id = session["id"]
            self.memory.embedding_space = self.store.embedding_space
            self.settings = self._default_settings()
            self._save_settings()
            wm = self.store.get_working(self.session_id)
            self._publish("reset", {"session": session, "message": "演示数据已重置"})
            self._publish("settings.updated", {"settings": dict(self.settings)})
            self._publish("wm.updated", {"working_memory": wm})
            self._publish("stats.updated", {"stats": self.store.stats(self.session_id)})
            self._stage("complete", "done", "重置完成")
            return {"session": session, "feed_seq": self.store.last_feed_seq()}

    # -------------------------------------------------------------- snapshots
    def close(self) -> None:
        self.interrupt()
        self.store.close()

    def get_bootstrap(self) -> dict:
        with self.turn_lock:
            session = self.store.get_session(self.session_id)
            wm = self.store.get_working(self.session_id)
            return {
                "app": {
                    "name": "智能体开发控制台",
                    "version": "1.1.0",
                    "ui_tier": "developer",
                    "agent_name": self.config["agent"].get("name", ""),
                    "agent_label": "智能体",
                },
                "server_time": now_iso(),
                "session": session,
                "config": {
                    "model": public_model_config(self.config),
                    "memory": public_memory_config(self.config),
                    "agent": {
                        "name": self.config["agent"].get("name", ""),
                        "label": "智能体",
                        "persona": self.config["agent"].get("persona", ""),
                        "max_working_turns": self.config["agent"].get("max_working_turns", 16),
                        "max_working_events": self.config["agent"].get("max_working_events", 30),
                        "retrieve_top_k": self.memory.retrieval_cfg.get("top_k", self.config["agent"].get("retrieve_top_k", 4)),
                    },
                },
                "settings": dict(self.settings),
                "working_memory": wm,
                "memory_status": self.memory.status(),
                "memories": self.store.get_memories(limit=300),
                "memory_ops": self.store.list_memory_ops(limit=30),
                "traces": self.store.list_traces(limit=60),
                "events": self.store.list_perceptions(self.session_id, limit=60),
                "turns": self.store.get_turns(self.session_id, limit=80),
                "stats": self.store.stats(self.session_id),
                "feed_seq": self.store.last_feed_seq(),
                "subscribers": self.hub.subscriber_count,
                "meta": {
                    "memory_types": MEMORY_TYPE_LABELS,
                    "source_labels": SOURCE_LABELS,
                    "generating": self.is_generating(),
                },
            }
