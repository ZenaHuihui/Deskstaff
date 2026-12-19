"""Realtime audio/video full-duplex session manager for the Chief of Staff demo.

The transport protocol lives in ``duplex.py``; this module owns session state,
input toggles, streaming buffers, event rings, persistence and lifecycle.
"""
from __future__ import annotations

import base64
import json
import math
import queue
import threading
import time
import uuid

from .chief_base import _new_id, now_iso
from .config import DEFAULT_CONFIG, deep_merge
from .duplex import DuplexTransportError, MiniCPMDuplexTransport, MockDuplexTransport
from .remote_model import is_minicpm_provider

EVENT_RING_MAX = 1500
AUDIO_MAX_QUEUE_BYTES = 2 * 1024 * 1024
VIDEO_MAX_QUEUE_FRAMES = 32


class DuplexSession:
    def __init__(self, session_id: str, mode: str, persona_id: str, inputs: dict, config: dict,
                 limits: dict, transport_kind: str):
        self.id = session_id
        self.mode = mode
        self.persona_id = persona_id
        self.inputs = dict(inputs)
        self.config = dict(config)
        self.limits = dict(limits)
        self.transport_kind = transport_kind
        self.mock = transport_kind == "mock_duplex"
        self.status = "connecting"
        self.error = ""
        self.close_reason = ""
        self.close_detail = ""
        self.remote_session_id = ""
        self.backend_mode = "full_duplex"
        self.init_payload: dict = {}
        self.user_closing = False
        self.auto_continue = True
        self.rotation_count = 0
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 0
        self.reconnect_in_progress = False
        self.created_at = now_iso()
        self.started_at: str | None = None
        self.closed_at: str | None = None
        self.lock = threading.RLock()
        self.input_lock = threading.Lock()
        self.input_event = threading.Event()
        self.stop_writer = threading.Event()
        self.finalized = False
        self.transport = None
        self.timer: threading.Timer | None = None
        self.writer: threading.Thread | None = None
        self.events: list[dict] = []
        self.next_seq = 0
        self.subscribers: list[queue.Queue] = []
        self.pending_audio = bytearray()
        self.pending_audio_started_at: float | None = None
        self.last_audio_sent_at: float = 0.0
        self.pending_frames: list[str] = []
        self.pending_video_started_at: float | None = None
        self.pending_force_listen = False
        self.transcript: list[str] = []
        self.stats = {
            "audio_chunks_in": 0, "audio_bytes_in": 0, "video_frames_in": 0,
            "audio_chunks_dropped": 0, "video_frames_dropped": 0,
            "appends_sent": 0, "audio_bytes_forwarded": 0, "video_frames_forwarded": 0,
            "output_text_chunks": 0, "output_text_chars": 0,
            "output_audio_chunks": 0, "output_audio_bytes": 0, "output_listen_events": 0,
            "silence_windows_sent": 0,
        }

    def publish(self, type_: str, data: dict | None = None) -> dict:
        with self.lock:
            self.next_seq += 1
            event = {"seq": self.next_seq, "ts": now_iso(), "type": type_, "data": data or {}}
            self.events.append(event)
            if len(self.events) > EVENT_RING_MAX:
                del self.events[:len(self.events) - EVENT_RING_MAX]
            subscribers = list(self.subscribers)
        for q in subscribers:
            try:
                q.put_nowait(event)
            except queue.Full:
                pass
        return event

    def events_after(self, after: int = 0, limit: int = 200) -> tuple[list[dict], int]:
        with self.lock:
            events = [e for e in self.events if e["seq"] > int(after)]
            return events[:max(1, int(limit))], self.next_seq

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=2000)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def snapshot(self, include_transcript: bool = True) -> dict:
        with self.lock:
            text = "".join(self.transcript)
            return {
                "id": self.id,
                "mode": self.mode,
                "persona_id": self.persona_id,
                "status": self.status,
                "inputs": dict(self.inputs),
                "config": dict(self.config),
                "limits": dict(self.limits),
                "remote_session_id": self.remote_session_id,
                "backend_mode": self.backend_mode,
                "transport": self.transport_kind,
                "mock": self.mock,
                "created_at": self.created_at,
                "started_at": self.started_at,
                "closed_at": self.closed_at,
                "close_reason": self.close_reason,
                "close_detail": self.close_detail,
                "error": self.error,
                "auto_continue": self.auto_continue,
                "rotation_count": self.rotation_count,
                "reconnect_attempts": self.reconnect_attempts,
                "stats": dict(self.stats),
                "pending": {"audio_bytes": len(self.pending_audio), "video_frames": len(self.pending_frames)},
                "latest_seq": self.next_seq,
                "transcript": text[-6000:] if include_transcript else "",
            }


def _bounded_number(value, name: str, low: float, high: float, default: float) -> float:
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 必须是数字") from exc
    if not math.isfinite(number) or number < low or number > high:
        raise ValueError(f"{name} 必须在 {low}–{high} 之间")
    return number


def _strip_data_url(value: str) -> str:
    text = str(value or "").strip()
    if text.startswith("data:") and "," in text:
        _, _, text = text.partition(",")
    return text.strip()


def decode_base64_field(value, field: str, *, max_bytes: int, require_jpeg: bool = False) -> tuple[bytes, str]:
    text = _strip_data_url(value) if isinstance(value, str) else ""
    if not text:
        raise ValueError(f"{field} 不能为空（需要 base64 字符串）")
    try:
        raw = base64.b64decode(text, validate=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"{field} 不是合法的 base64") from exc
    if not raw:
        raise ValueError(f"{field} 解码后为空")
    if len(raw) > max_bytes:
        raise ValueError(f"{field} 超过大小上限 {max_bytes} 字节")
    if require_jpeg and not raw.startswith(b"\xff\xd8\xff"):
        raise ValueError(f"{field} 必须是 JPEG 图像字节")
    return raw, base64.b64encode(raw).decode("ascii")


class ChiefDuplexCoreMixin:
    # ------------------------------------------------------------ config
    def _duplex_cfg(self) -> dict:
        model_cfg = self.config.get("model") or {}
        base = deep_merge(DEFAULT_CONFIG["model"]["duplex"], model_cfg.get("duplex") or {})
        if not base.get("api_key_env"):
            base["api_key_env"] = (model_cfg.get("realtime") or {}).get("api_key_env") or "MAP_API_KEY"
        return base

    def _duplex_transport_kind(self) -> str:
        provider = str((self.config.get("model") or {}).get("provider", "mock")).lower()
        if provider == "mock":
            return "mock_duplex"
        if is_minicpm_provider(provider):
            return "minicpm_duplex"
        raise ValueError("当前主模型 provider 不支持 audio/video 双工；请使用 minicpm_realtime 或 mock")

    def realtime_capabilities(self) -> dict:
        try:
            kind = self._duplex_transport_kind()
        except ValueError:
            kind = "unsupported"
        cfg = self._duplex_cfg()
        return {
            "modes": ["audio", "video"],
            "transport": kind,
            "supported": kind != "unsupported",
            "api_limits": {"audio": 600, "video": 300},
            "configured_max_seconds": {"audio": int(cfg.get("audio_max_seconds", 600)),
                                       "video": int(cfg.get("video_max_seconds", 300))},
            "auto_continue": bool(cfg.get("auto_continue", True)),
            "auto_continue_note": "默认到单段时长后自动轮换新的上游会话（本地 session_id 不变），持续对话不断开；轮换后的新上游会话不保留旧会话上下文",
            "audio_input": {"encoding": "base64", "dtype": "float32", "endian": "little",
                            "sample_rate": 16000, "channels": 1},
            "video_input": {"encoding": "base64", "format": "jpeg", "max_frames_per_call": 8,
                            "max_frame_bytes": 2 * 1024 * 1024},
            "audio_output": {"encoding": "base64", "dtype": "float32", "endian": "little",
                             "sample_rate": 24000, "channels": 1},
            "inputs": ["audio", "video"],
            "video_requires_audio": True,
            "video_frames_per_window_default": int(cfg.get("video_frames_per_window", 1) or 1),
            "input_toggles": ["audio", "video", "force_listen", "max_slice_nums"],
            "endpoints": {
                "create": "POST /api/chief/realtime/sessions",
                "inputs": "PATCH /api/chief/realtime/sessions/{id}/inputs",
                "append": "POST /api/chief/realtime/sessions/{id}/input/append",
                "audio": "POST /api/chief/realtime/sessions/{id}/input/audio",
                "video": "POST /api/chief/realtime/sessions/{id}/input/video",
                "events": "GET /api/chief/realtime/sessions/{id}/events?after=0",
                "stream": "GET /api/chief/realtime/sessions/{id}/stream",
                "close": "POST /api/chief/realtime/sessions/{id}/close",
            },
        }

    def _realtime_cleanup_stale(self) -> None:
        try:
            with self.lock:
                self.conn.execute(
                    "UPDATE chief_realtime_sessions SET status='closed', close_reason='process_restart', "
                    "error='服务重启，会话已关闭', closed_at=? WHERE status IN ('connecting','active')",
                    (now_iso(),),
                )
                self.conn.commit()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ create
    def _build_duplex_system_prompt(self, persona_id: str, extra: str = "") -> str:
        base = self.persona_engine.system_prompt(persona_id)
        prompt = base + (
            "\n\n[实时双工模式]\n"
            "你正在与用户进行实时语音/视频全双工交流。请用简短、自然的口语回应，避免长列表和 Markdown 格式；"
            "听到或看到的内容如果不确定，直接说明，不要编造。"
        )
        if extra:
            prompt += "\n\n[调用方补充指令]\n" + str(extra)
        return prompt

    def create_realtime_session(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        mode = str(data.get("mode") or "").strip().lower()
        if mode not in {"audio", "video"}:
            raise ValueError("mode 仅支持 audio 或 video（文本对话请使用 /api/chief/chat）")
        transport_kind = self._duplex_transport_kind()
        cfg = self._duplex_cfg()
        max_seconds = int(cfg.get("audio_max_seconds" if mode == "audio" else "video_max_seconds", 600 if mode == "audio" else 300))
        max_seconds = min(max_seconds, 600 if mode == "audio" else 300)

        persona_id = str(data.get("persona_id") or self.get_active_persona_id())
        if not self.persona_registry.exists(persona_id):
            raise ValueError("未知的人格 ID")
        card = self.persona_registry.get(persona_id)

        raw_inputs = data.get("inputs") if isinstance(data.get("inputs"), dict) else {}
        audio_enabled = bool(raw_inputs.get("audio", True))
        video_enabled = bool(raw_inputs.get("video", mode == "video"))
        if mode == "audio" and video_enabled:
            raise ValueError("audio 模式不支持 video 输入")
        if video_enabled and not audio_enabled:
            raise ValueError("video 输入依赖 audio：MiniCPM-o 全双工视频输入必须与音频同帧发送，请同时开启 audio 输入")
        if not audio_enabled and not video_enabled:
            raise ValueError("至少需要开启 audio 或 video 输入之一")

        raw_cfg = data.get("config") if isinstance(data.get("config"), dict) else {}
        duration_default = float(max_seconds)
        duration = _bounded_number(data.get("duration_seconds", raw_cfg.get("duration_seconds")),
                                   "duration_seconds", 1.0, float(max_seconds), duration_default)
        generate_audio = bool(raw_cfg.get("generate_audio", True))
        tts_enabled = bool(raw_cfg.get("tts_enabled", generate_audio))
        length_penalty = _bounded_number(raw_cfg.get("length_penalty"), "config.length_penalty", 0.1, 10.0, 1.0)
        max_slice_nums = int(_bounded_number(raw_cfg.get("max_slice_nums"), "config.max_slice_nums", 1, 9, 1))
        force_listen = bool(raw_cfg.get("force_listen", False))
        outputs = data.get("outputs") if isinstance(data.get("outputs"), dict) else {}
        if "audio" in outputs and not bool(outputs["audio"]):
            generate_audio, tts_enabled = False, False

        extra_prompt = str(data.get("system_prompt") or "").strip()
        proactive_cfg = data.get("proactive")
        if proactive_cfg and hasattr(self, "_build_proactive_duplex_prompt"):
            try:
                scenario_id = proactive_cfg.get("scenario_id") if isinstance(proactive_cfg, dict) else ""
                threshold = proactive_cfg.get("still_threshold_seconds") if isinstance(proactive_cfg, dict) else None
                proactive_prompt = self._build_proactive_duplex_prompt(scenario_id, threshold)
            except Exception:  # noqa: BLE001 - prompt addition must never fail session creation
                proactive_prompt = ""
            if proactive_prompt:
                extra_prompt = (extra_prompt + "\n\n" + proactive_prompt).strip()
        if len(extra_prompt) > 12000:
            raise ValueError("system_prompt 不能超过 12000 字")
        init_payload: dict = {
            "system_prompt": self._build_duplex_system_prompt(persona_id, extra_prompt),
            "config": {
                "generate_audio": generate_audio,
                "tts_enabled": tts_enabled,
                "length_penalty": length_penalty,
            },
        }
        voice = data.get("voice")
        if isinstance(voice, dict) and voice:
            clean_voice = {}
            for key, field in (("ref_audio_base64", "voice.ref_audio_base64"),
                               ("tts_ref_audio_base64", "voice.tts_ref_audio_base64")):
                if voice.get(key):
                    _raw, normalized = decode_base64_field(voice[key], field, max_bytes=4 * 1024 * 1024)
                    clean_voice[key] = normalized
            if clean_voice:
                init_payload["voice"] = clean_voice

        session_id = _new_id("rt")
        auto_continue = (
            bool(data["auto_continue"]) if "auto_continue" in data
            else bool(cfg.get("auto_continue", True))
        )
        inputs = {"audio": audio_enabled, "video": video_enabled, "force_listen": force_listen,
                  "max_slice_nums": max_slice_nums}
        session_config = {"generate_audio": generate_audio, "tts_enabled": tts_enabled,
                          "length_penalty": length_penalty, "max_slice_nums": max_slice_nums,
                          "duration_seconds": duration, "persona_name": card.name,
                          "auto_continue": auto_continue}
        limits = {
            "max_duration_seconds": max_seconds,
            "audio_input": {"encoding": "base64", "dtype": "float32", "endian": "little", "sample_rate": 16000, "channels": 1},
            "video_input": {"encoding": "base64", "format": "jpeg", "max_frame_bytes": 2 * 1024 * 1024, "max_frames_per_append": 8},
            "audio_output": {"encoding": "base64", "dtype": "float32", "endian": "little", "sample_rate": 24000, "channels": 1},
        }
        session = DuplexSession(session_id, mode, persona_id, inputs, session_config, limits, transport_kind)
        session.auto_continue = auto_continue
        session.init_payload = init_payload
        try:
            max_attempts = int(cfg.get("reconnect_max_attempts", 3) or 0)
        except (TypeError, ValueError):
            max_attempts = 3
        session.max_reconnect_attempts = max(0, max_attempts) if cfg.get("auto_reconnect", True) else 0
        self._realtime_sessions[session_id] = session
        self._persist_duplex_session(session)

        transport = self._build_duplex_transport(session, cfg)
        session.transport = transport
        try:
            transport.start()
        except Exception as exc:  # noqa: BLE001
            self._finalize_duplex(session, "error", reason="start_failed", error=str(exc))
            raise RuntimeError(f"双工会话启动失败：{exc}") from exc

        session.started_at = now_iso()
        session.status = "active"
        self._arm_duplex_timer(session)
        session.writer = threading.Thread(target=self._duplex_writer_loop, args=(session,), daemon=True,
                                          name=f"duplex-writer-{session_id[-6:]}")
        session.writer.start()
        self._persist_duplex_session(session)
        self._emit("duplex.created", {"session_id": session_id, "mode": mode, "persona_id": persona_id,
                                      "transport": transport_kind})
        proactive_cfg = data.get("proactive")
        if proactive_cfg and hasattr(self, "start_proactive_live"):
            try:
                self.start_proactive_live(session_id, proactive_cfg if isinstance(proactive_cfg, dict) else {})
            except Exception:  # noqa: BLE001 - watcher config must never fail session creation
                pass
        return session.snapshot()
    def _build_duplex_transport(self, session: DuplexSession, cfg: dict | None = None):
        cfg = cfg or self._duplex_cfg()

        def on_event(event):
            self._on_duplex_event(session, event)

        def on_closed(kind, error):
            self._on_duplex_closed(session, kind, error)

        if session.transport_kind == "mock_duplex":
            return MockDuplexTransport(session.mode, cfg, session.init_payload, on_event, on_closed)
        return MiniCPMDuplexTransport(session.mode, cfg, session.init_payload, on_event, on_closed)

    # ------------------------------------------------------------ events
    def _on_duplex_event(self, session: DuplexSession, event: dict) -> None:
        if not isinstance(event, dict):
            return
        etype = event.get("type")
        mock = bool(event.get("mock") or session.mock)
        if etype in {"session.queued", "session.queue_update"}:
            session.publish("queue", {"state": etype, "position": event.get("position"),
                                      "estimated_wait_s": event.get("estimated_wait_s"),
                                      "queue_length": event.get("queue_length"), "ticket_id": event.get("ticket_id")})
            return
        if etype == "session.queue_done":
            session.publish("queue", {"state": "queue_done"})
            return
        if etype == "session.created":
            session.remote_session_id = str(event.get("session_id") or session.remote_session_id)
            session.backend_mode = str(event.get("mode") or "full_duplex")
            session.publish("session.created", {"session_id": session.id, "remote_session_id": session.remote_session_id,
                                                "backend_mode": session.backend_mode, "mock": mock,
                                                "metrics": event.get("metrics") or {}})
            self._persist_duplex_session(session)
            return
        if etype == "response.output.delta":
            kind = str(event.get("kind") or "")
            base_data = {"response_id": event.get("response_id"), "input_id": event.get("input_id"),
                         "metrics": event.get("metrics") or {}, "mock": mock}
            out_text = ""
            with session.lock:
                if kind == "text":
                    text = event.get("text")
                    if isinstance(text, str) and text:
                        out_text = text
                        session.transcript.append(text)
                        if len(session.transcript) > 400:
                            session.transcript = session.transcript[-400:]
                        session.stats["output_text_chunks"] += 1
                        session.stats["output_text_chars"] += len(text)
                        session.publish("output.text", {**base_data, "text": text})
                elif kind == "audio":
                    audio = event.get("audio")
                    if isinstance(audio, str) and audio:
                        try:
                            audio_bytes = len(base64.b64decode(audio + "=" * (-len(audio) % 4), validate=False))
                        except Exception:  # noqa: BLE001
                            audio_bytes = int(len(audio) * 3 / 4)
                        session.stats["output_audio_chunks"] += 1
                        session.stats["output_audio_bytes"] += audio_bytes
                        session.publish("output.audio", {
                            **base_data, "audio": audio, "encoding": "base64", "dtype": "float32",
                            "endian": "little", "sample_rate": 24000, "channels": 1, "bytes": audio_bytes,
                        })
                elif kind == "listen":
                    session.stats["output_listen_events"] += 1
                    session.publish("output.listen", base_data)
            if hasattr(self, "_proactive_live_on_output"):
                try:
                    self._proactive_live_on_output(session, kind, out_text)
                except Exception:  # noqa: BLE001 - watcher must never break the duplex stream
                    pass
            return
        if etype in {"error", "session.error"}:
            err = event.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or err.get("detail") or json.dumps(err, ensure_ascii=False))
            else:
                msg = str(err or event.get("message") or "上游返回错误")
            self._handle_duplex_disconnect(session, "error", msg)
            return
        if etype == "session.closed":
            reason = str(event.get("reason") or "session.closed")
            if session.user_closing:
                self._finalize_duplex(session, "closed", reason=session.close_reason or reason, error="")
            else:
                self._handle_duplex_disconnect(session, "closed", reason)
            return
        session.publish("upstream.event", {"event_type": str(etype or "unknown")})

    def _on_duplex_closed(self, session: DuplexSession, kind: str, error: str) -> None:
        self._handle_duplex_disconnect(session, kind, error)

    def _handle_duplex_disconnect(self, session: DuplexSession, kind: str, detail: str) -> None:
        """Upstream closed/errored: try to rebuild the upstream WS transparently before giving up."""
        detail = str(detail or "")[:300]
        if session.finalized:
            return
        if session.user_closing:
            self._finalize_duplex(session, "closed", reason=session.close_reason or "user_stop", error="")
            return
        with session.lock:
            if session.reconnect_in_progress:
                return
            max_attempts = int(getattr(session, "max_reconnect_attempts", 0) or 0)
            can_reconnect = (
                session.status in {"active", "reconnecting"}
                and bool(session.init_payload)
                and session.reconnect_attempts < max_attempts
            )
        if can_reconnect:
            self._schedule_duplex_reconnect(session, detail, kind)
            return
        if kind == "error":
            self._finalize_duplex(session, "error", reason="upstream_error", error=detail or "上游连接异常", detail=detail)
        else:
            self._finalize_duplex(session, "closed", reason="remote_closed", error="", detail=detail)

    def _schedule_duplex_reconnect(self, session: DuplexSession, detail: str, kind: str,
                                   *, rotate: bool = False) -> None:
        with session.lock:
            if session.finalized or session.user_closing or session.reconnect_in_progress:
                return
            if rotate:
                if session.status != "active" or not session.init_payload:
                    return
                attempt = 0
                max_attempts = 0
            else:
                max_attempts = int(getattr(session, "max_reconnect_attempts", 0) or 0)
                if session.reconnect_attempts >= max_attempts:
                    return
                attempt = session.reconnect_attempts + 1
                session.reconnect_attempts = attempt
            session.reconnect_in_progress = True
            if session.timer is not None:
                try:
                    session.timer.cancel()
                except Exception:  # noqa: BLE001
                    pass
            session.status = "reconnecting"
            session.error = ""
            session.close_detail = detail[:300]
            old_transport = session.transport
        session.publish("reconnecting", {"attempt": attempt, "max_attempts": max_attempts,
                                         "reason": detail[:240], "kind": kind,
                                         "rotating": bool(rotate)})
        self._emit("duplex.reconnecting", {"session_id": session.id, "attempt": attempt,
                                           "max_attempts": max_attempts, "rotating": bool(rotate),
                                           "reason": detail[:240]})
        self._persist_duplex_session(session)
        if old_transport is not None:
            try:
                old_transport.close("rotate" if rotate else "reconnect")
            except Exception:  # noqa: BLE001
                pass
        cfg = self._duplex_cfg()
        try:
            base_delay = max(0.0, float(cfg.get("reconnect_delay_ms", 300)) / 1000.0)
        except (TypeError, ValueError):
            base_delay = 0.3
        delay = 0.05 if rotate else base_delay * attempt

        def worker():
            if session.stop_writer.wait(delay):
                return
            if session.finalized or session.user_closing:
                return
            try:
                transport = self._build_duplex_transport(session, cfg)
                session.transport = transport
                transport.start()
                with session.lock:
                    need_close = session.finalized or session.user_closing
                    if not need_close:
                        session.status = "active"
                        session.reconnect_in_progress = False
                        session.reconnect_attempts = 0
                        session.remote_session_id = transport.remote_session_id or session.remote_session_id
                        session.backend_mode = transport.backend_mode or session.backend_mode
                        session.error = ""
                        session.close_detail = ""
                        session.last_audio_sent_at = 0.0
                        if rotate:
                            session.rotation_count += 1
                if need_close:
                    try:
                        transport.close("user_stop")
                    except Exception:  # noqa: BLE001
                        pass
                    return
                # Restart the local duration clock for the new upstream session.
                self._arm_duplex_timer(session)
                session.input_event.set()
                session.publish("session.recreated", {"remote_session_id": session.remote_session_id,
                                                      "backend_mode": session.backend_mode,
                                                      "attempt": attempt, "mock": session.mock,
                                                      "rotated": bool(rotate),
                                                      "reason": "duration_limit" if rotate else ""})
                self._emit("duplex.recreated", {"session_id": session.id,
                                                "remote_session_id": session.remote_session_id,
                                                "attempt": attempt, "rotated": bool(rotate)})
                self._persist_duplex_session(session)
            except Exception as exc:  # noqa: BLE001
                with session.lock:
                    session.reconnect_in_progress = False
                    if session.finalized or session.user_closing:
                        return
                    attempts = session.reconnect_attempts
                    max_attempts_now = session.max_reconnect_attempts
                if rotate:
                    self._handle_duplex_disconnect(session, "error", f"会话自动续接失败：{exc}")
                    return
                if attempts < max_attempts_now:
                    self._schedule_duplex_reconnect(session, f"reconnect attempt {attempt} failed: {exc}", kind)
                else:
                    self._finalize_duplex(session, "error", reason="reconnect_failed",
                                          error=f"上游连接中断，自动重建失败：{exc}", detail=str(exc)[:300])

        threading.Thread(target=worker, daemon=True, name=f"duplex-reconnect-{session.id[-6:]}-{attempt}").start()

    def _arm_duplex_timer(self, session: DuplexSession) -> None:
        if session.finalized or session.user_closing:
            return
        if session.timer is not None:
            try:
                session.timer.cancel()
            except Exception:  # noqa: BLE001
                pass
        try:
            duration = float(session.config.get("duration_seconds") or 0)
        except (TypeError, ValueError):
            duration = 0.0
        if duration <= 0:
            session.timer = None
            return
        timer = threading.Timer(duration, lambda: self._duplex_auto_close(session.id))
        timer.daemon = True
        session.timer = timer
        timer.start()

    def _duplex_auto_close(self, session_id: str) -> None:
        session = self._realtime_sessions.get(session_id)
        if not session or session.finalized or session.user_closing:
            return
        if session.auto_continue:
            # Duration limit reached: transparently rotate to a fresh upstream session
            # instead of ending the local conversation (official caps: audio 600s / video 300s).
            if session.status == "active" and not session.reconnect_in_progress:
                self._schedule_duplex_reconnect(session, "duration_limit", "duration_limit", rotate=True)
            return
        try:
            self.close_realtime_session(session_id, reason="duration_limit")
        except Exception:  # noqa: BLE001
            pass

    def _finalize_duplex(self, session: DuplexSession, status: str, *, reason: str = "", error: str = "",
                         detail: str = "") -> None:
        with session.lock:
            if session.finalized:
                return
            session.finalized = True
            session.reconnect_in_progress = False
            session.status = status
            session.error = error
            session.close_reason = reason
            if detail:
                session.close_detail = str(detail)[:300]
            session.closed_at = now_iso()
        self._realtime_sessions[session.id] = session
        if session.timer is not None:
            try:
                session.timer.cancel()
            except Exception:  # noqa: BLE001
                pass
        session.stop_writer.set()
        session.input_event.set()
        if status == "error":
            session.publish("error", {"error": error, "reason": reason})
        session.publish("closed", {"status": status, "reason": reason, "error": error})
        self._persist_duplex_session(session)
        self._emit("duplex.closed" if status == "closed" else "duplex.error",
                   {"session_id": session.id, "status": status, "reason": reason, "error": error})
        if hasattr(self, "_proactive_live_on_close"):
            try:
                self._proactive_live_on_close(session)
            except Exception:  # noqa: BLE001
                pass

    def _persist_duplex_session(self, session: DuplexSession) -> None:
        try:
            snap = session.snapshot(include_transcript=True)
            with self.lock:
                self.conn.execute(
                    "INSERT INTO chief_realtime_sessions(id,mode,persona_id,status,inputs_json,config_json,"
                    "limits_json,stats_json,error,close_reason,remote_session_id,created_at,started_at,closed_at,transcript) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET status=excluded.status, inputs_json=excluded.inputs_json, "
                    "config_json=excluded.config_json, stats_json=excluded.stats_json, error=excluded.error, "
                    "close_reason=excluded.close_reason, remote_session_id=excluded.remote_session_id, "
                    "started_at=excluded.started_at, closed_at=excluded.closed_at, transcript=excluded.transcript",
                    (snap["id"], snap["mode"], snap["persona_id"], snap["status"],
                     json.dumps(snap["inputs"], ensure_ascii=False), json.dumps(snap["config"], ensure_ascii=False),
                     json.dumps(snap["limits"], ensure_ascii=False), json.dumps(snap["stats"], ensure_ascii=False),
                     snap["error"], snap["close_reason"], snap["remote_session_id"], snap["created_at"],
                     snap["started_at"], snap["closed_at"], snap["transcript"]),
                )
                self.conn.commit()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------- read
    def _get_live_realtime(self, session_id: str) -> DuplexSession | None:
        return self._realtime_sessions.get(str(session_id))
    def _get_live_realtime_session(self, session_id: str) -> DuplexSession | None:
        return self._get_live_realtime(session_id)

    def _require_live_realtime(self, session_id: str) -> DuplexSession:
        session = self._get_live_realtime(session_id)
        if session is not None:
            return session
        exists = self._realtime_db_row(session_id)
        if not exists:
            raise KeyError("实时会话不存在")
        raise ValueError("实时会话已结束（仅保留历史记录）")

    def _realtime_db_row(self, session_id: str) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_realtime_sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        for source, target in (("inputs_json", "inputs"), ("config_json", "config"),
                               ("limits_json", "limits"), ("stats_json", "stats")):
            try:
                item[target] = json.loads(item.pop(source) or "{}")
            except json.JSONDecodeError:
                item[target] = {}
        item.update({"transport": "historical", "mock": False, "latest_seq": 0, "pending": {"audio_bytes": 0, "video_frames": 0}})
        return item

    def get_realtime_session(self, session_id: str) -> dict:
        live = self._get_live_realtime(session_id)
        if live is not None:
            return live.snapshot()
        row = self._realtime_db_row(session_id)
        if not row:
            raise KeyError("实时会话不存在")
        return row

    def list_realtime_sessions(self, limit: int = 30) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM chief_realtime_sessions ORDER BY created_at DESC LIMIT ?",
                                     (max(1, min(100, int(limit))),)).fetchall()
        out: list[dict] = []
        seen: set[str] = set()
        for row in rows:
            sid = row["id"]
            seen.add(sid)
            live = self._get_live_realtime(sid)
            out.append(live.snapshot(include_transcript=False) if live is not None else self._realtime_db_row(sid))
        for sid, live in self._realtime_sessions.items():
            if sid not in seen:
                out.insert(0, live.snapshot(include_transcript=False))
        out.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        return out[:max(1, min(100, int(limit)))]

    def realtime_session_events(self, session_id: str, after: int = 0, limit: int = 200) -> dict:
        live = self._get_live_realtime(session_id)
        if live is not None:
            events, latest = live.events_after(after=after, limit=limit)
            return {"session_id": session_id, "events": events, "latest_seq": latest, "session": live.snapshot(include_transcript=False)}
        row = self._realtime_db_row(session_id)
        if not row:
            raise KeyError("实时会话不存在")
        return {"session_id": session_id, "events": [], "latest_seq": 0, "session": row}

    def close_realtime_session(self, session_id: str, reason: str = "user_stop") -> dict:
        session = self._realtime_sessions.get(session_id)
        if session is None:
            row = self._realtime_db_row(session_id)
            if not row:
                raise KeyError("实时会话不存在")
            return row
        if session.finalized:
            return session.snapshot()
        session.user_closing = True
        transport = session.transport
        if transport is not None:
            try:
                transport.close(str(reason or "user_stop"))
            except Exception:  # noqa: BLE001
                pass
        self._finalize_duplex(session, "closed", reason=str(reason or "user_stop"), error="")
        return session.snapshot()
