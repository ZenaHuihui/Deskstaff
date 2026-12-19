"""Streaming input + live input toggles for realtime duplex sessions."""
from __future__ import annotations

import base64
import time

from .chief_duplex_core import (
    AUDIO_MAX_QUEUE_BYTES,
    VIDEO_MAX_QUEUE_FRAMES,
    _bounded_number,
    decode_base64_field,
)

AUDIO_INPUT_MAX_BYTES = 512 * 1024
FRAME_MAX_BYTES = 2 * 1024 * 1024
MAX_FRAMES_PER_CALL = 8
_APPEND_KEYS = {"audio", "video_frames", "frames", "frame", "force_listen", "max_slice_nums",
                "sample_rate", "channels", "dtype", "format"}


def _validate_audio_decl(data: dict) -> None:
    if data.get("sample_rate") is not None and str(data.get("sample_rate")) != "16000":
        raise ValueError("audio 采样率必须为 16000Hz（单声道）")
    if data.get("channels") is not None and str(data.get("channels")) != "1":
        raise ValueError("audio 必须是单声道（channels=1）")
    fmt = str(data.get("dtype") or data.get("format") or "").strip().lower()
    if fmt and fmt not in {"float32", "f32le", "f32"}:
        raise ValueError("audio 必须是 float32 小端 PCM（dtype=float32）")


class ChiefDuplexInputMixin:
    # -------------------------------------------------------- input toggles
    def update_realtime_inputs(self, session_id: str, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        allowed = {"audio", "video", "force_listen", "max_slice_nums"}
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise ValueError(f"不支持的输入控制字段：{', '.join(unknown)}（可用：{', '.join(sorted(allowed))}）")
        if not data:
            raise ValueError("至少提供一个输入控制字段")
        session = self._require_active_duplex(session_id)
        with session.lock:
            # Evaluate the resulting input set as a whole so combined PATCH bodies
            # such as {"audio": true, "video": true} or {"video": false, "audio": false}
            # are validated atomically.
            cur_audio = bool(session.inputs.get("audio"))
            cur_video = bool(session.inputs.get("video"))
            want_audio = bool(data["audio"]) if "audio" in data else cur_audio
            want_video = bool(data["video"]) if "video" in data else cur_video
            if want_video and session.mode == "audio":
                raise ValueError("audio 模式不支持 video 输入")
            if want_video and not want_audio:
                if cur_video and "video" not in data:
                    raise ValueError("video 双工需要连续音频：请先关闭 video 输入，再关闭 audio 输入")
                raise ValueError("video 输入依赖 audio：请同时保持 audio 输入开启")
            if "video" in data:
                session.inputs["video"] = want_video
                if not want_video:
                    with session.input_lock:
                        dropped = len(session.pending_frames)
                        session.pending_frames.clear()
                        session.pending_video_started_at = None
                        session.stats["video_frames_dropped"] += dropped
            if "audio" in data:
                session.inputs["audio"] = want_audio
                if not want_audio:
                    with session.input_lock:
                        if session.pending_audio:
                            session.stats["audio_chunks_dropped"] += 1
                        session.pending_audio.clear()
                        session.pending_audio_started_at = None
            if "force_listen" in data:
                force = bool(data["force_listen"])
                session.inputs["force_listen"] = force
                if force:
                    with session.input_lock:
                        session.pending_force_listen = True
            if "max_slice_nums" in data:
                value = int(_bounded_number(data["max_slice_nums"], "max_slice_nums", 1, 9, 1))
                session.config["max_slice_nums"] = value
                session.inputs["max_slice_nums"] = value
        session.input_event.set()
        session.publish("inputs.updated", {"inputs": dict(session.inputs),
                                           "max_slice_nums": session.config.get("max_slice_nums")})
        self._persist_duplex_session(session)
        return session.snapshot(include_transcript=False)

    def _require_active_duplex(self, session_id: str):
        session = self._require_live_realtime(session_id)
        if session.finalized or session.status not in {"active", "reconnecting"}:
            raise ValueError(f"实时会话当前状态为 {session.status}，不能继续输入或修改开关")
        return session

    # ---------------------------------------------------- queue helpers
    @staticmethod
    def _queue_audio_raw(session, raw: bytes) -> None:
        with session.input_lock:
            if not session.pending_audio or getattr(session, "pending_audio_started_at", None) is None:
                session.pending_audio_started_at = time.monotonic()
            session.pending_audio.extend(raw)
            overflow = len(session.pending_audio) - AUDIO_MAX_QUEUE_BYTES
            if overflow > 0:
                del session.pending_audio[:overflow]
                session.stats["audio_chunks_dropped"] += 1
            session.stats["audio_chunks_in"] += 1
            session.stats["audio_bytes_in"] += len(raw)
            session.input_event.set()

    @staticmethod
    def _queue_frames(session, frames: list[str]) -> int:
        dropped = 0
        with session.input_lock:
            if not session.pending_frames or getattr(session, "pending_video_started_at", None) is None:
                session.pending_video_started_at = time.monotonic()
            session.pending_frames.extend(frames)
            overflow = len(session.pending_frames) - VIDEO_MAX_QUEUE_FRAMES
            if overflow > 0:
                del session.pending_frames[:overflow]
                dropped = overflow
                session.stats["video_frames_dropped"] += overflow
            session.stats["video_frames_in"] += len(frames)
            session.input_event.set()
        return dropped

    # ---------------------------------------------------- append endpoints
    def append_realtime_audio(self, session_id: str, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        session = self._require_active_duplex(session_id)
        if data.get("audio") in (None, ""):
            raise ValueError("audio 字段必填（16kHz 单声道 float32 PCM 的 base64）")
        if not session.inputs.get("audio"):
            with session.lock:
                session.stats["audio_chunks_dropped"] += 1
            return {"accepted": False, "dropped": True, "reason": "audio_input_disabled",
                    "session": session.snapshot(include_transcript=False)}
        _validate_audio_decl(data)
        raw, _normalized = decode_base64_field(data["audio"], "audio", max_bytes=AUDIO_INPUT_MAX_BYTES)
        if len(raw) % 4 != 0:
            raise ValueError("audio 必须是 float32 PCM，解码字节数需为 4 的倍数")
        self._queue_audio_raw(session, raw)
        if data.get("force_listen") is True:
            with session.input_lock:
                session.pending_force_listen = True
            session.input_event.set()
        return {"accepted": True, "dropped": False, "queued_bytes": len(raw), "mode": session.mode,
                "session": session.snapshot(include_transcript=False)}

    def _normalize_frames(self, raw_frames) -> list[str]:
        if not isinstance(raw_frames, list) or not raw_frames:
            raise ValueError("video_frames 必须是非空 base64 JPEG 字符串数组")
        if len(raw_frames) > MAX_FRAMES_PER_CALL:
            raise ValueError(f"单次最多提交 {MAX_FRAMES_PER_CALL} 帧（当前 {len(raw_frames)} 帧）")
        normalized = []
        for index, item in enumerate(raw_frames):
            _raw, clean = decode_base64_field(item, f"video_frames[{index}]", max_bytes=FRAME_MAX_BYTES, require_jpeg=True)
            normalized.append(clean)
        return normalized

    def append_realtime_video(self, session_id: str, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        session = self._require_active_duplex(session_id)
        if session.mode != "video":
            raise ValueError("当前会话为 audio 模式，不接受视频帧输入")
        raw_frames = data.get("video_frames")
        if raw_frames is None and data.get("frame") is not None:
            raw_frames = [data.get("frame")]
        if not isinstance(raw_frames, list) or not raw_frames:
            raise ValueError("video_frames 必须是非空 base64 JPEG 字符串数组")
        if not session.inputs.get("video"):
            with session.lock:
                session.stats["video_frames_dropped"] += len(raw_frames)
            return {"accepted": False, "dropped": True, "reason": "video_input_disabled",
                    "session": session.snapshot(include_transcript=False)}
        normalized = self._normalize_frames(raw_frames)
        dropped = self._queue_frames(session, normalized)
        if data.get("force_listen") is True:
            with session.input_lock:
                session.pending_force_listen = True
            session.input_event.set()
        return {"accepted": True, "dropped": False, "frames_accepted": len(normalized),
                "frames_dropped_from_queue": dropped, "mode": session.mode,
                "session": session.snapshot(include_transcript=False)}

    def append_realtime_input(self, session_id: str, data: dict) -> dict:
        """Combined ``input.append`` shaped endpoint: audio + video_frames + controls."""
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        unknown = sorted(set(data) - _APPEND_KEYS)
        if unknown:
            raise ValueError(f"不支持的输入字段：{', '.join(unknown)}")
        session = self._require_active_duplex(session_id)
        has_audio = data.get("audio") not in (None, "")
        raw_frames = data.get("video_frames")
        if raw_frames is None and data.get("frames") is not None:
            raw_frames = data.get("frames")
        if raw_frames is None and data.get("frame") is not None:
            raw_frames = [data.get("frame")]
        has_video = raw_frames is not None
        force = bool(data.get("force_listen") is True)
        if not has_audio and not has_video and not force and "max_slice_nums" not in data:
            raise ValueError("输入为空：至少提供 audio、video_frames 或 force_listen 之一")
        audio_accepted = False
        video_accepted = False
        dropped_audio = 0
        dropped_video = 0
        if has_audio:
            if not session.inputs.get("audio"):
                dropped_audio = 1
                with session.lock:
                    session.stats["audio_chunks_dropped"] += 1
            else:
                _validate_audio_decl(data)
                raw, _ = decode_base64_field(data["audio"], "audio", max_bytes=AUDIO_INPUT_MAX_BYTES)
                if len(raw) % 4 != 0:
                    raise ValueError("audio 必须是 float32 PCM，解码字节数需为 4 的倍数")
                self._queue_audio_raw(session, raw)
                audio_accepted = True
        if has_video:
            if session.mode != "video":
                raise ValueError("当前会话为 audio 模式，不接受 video_frames 输入")
            if not session.inputs.get("video"):
                try:
                    dropped_video = len(raw_frames) if isinstance(raw_frames, list) else 1
                except Exception:  # noqa: BLE001
                    dropped_video = 0
                with session.lock:
                    session.stats["video_frames_dropped"] += dropped_video
            else:
                normalized = self._normalize_frames(raw_frames)
                self._queue_frames(session, normalized)
                video_accepted = True
                dropped_video = 0
        if "max_slice_nums" in data:
            value = int(_bounded_number(data["max_slice_nums"], "max_slice_nums", 1, 9, 1))
            with session.lock:
                session.config["max_slice_nums"] = value
                session.inputs["max_slice_nums"] = value
        if force:
            with session.input_lock:
                session.pending_force_listen = True
            session.input_event.set()
        accepted = audio_accepted or video_accepted or force or "max_slice_nums" in data
        return {
            "accepted": accepted, "audio_accepted": audio_accepted, "video_accepted": video_accepted,
            "dropped": {"audio_chunks": dropped_audio, "video_frames": dropped_video},
            "mode": session.mode, "session": session.snapshot(include_transcript=False),
        }

    # -------------------------------------------------------- writer loop
    def _flush_duplex_input(self, session) -> bool:
        """Batch audio into ~1.0s windows and send at most one valid ``input.append``.

        Rules enforced here (matching the MAP full-duplex protocol):
        * MiniCPM-o advances one ~1s Omni-Flow step per ``input.append``.
        * Every full-duplex ``input.append`` MUST carry ``audio`` — the upstream
          backend raises ``full_duplex input requires audio`` (surfaced as
          ``session.closed {reason:"backend_error"}``) for frame-only or
          force_listen-only appends. Video frames therefore only ever ride on an
          audio window; if no microphone audio is flowing, a 1s silence window is
          synthesised to carry the latest frame / pending force_listen.
        * At most ``video_frames_per_window`` (default 1) latest JPEG frames are
          attached per audio window; older queued frames are dropped.
        """
        cfg = self._duplex_cfg()
        try:
            window_seconds = max(0.2, float(cfg.get("audio_window_seconds", 1.0)))
        except (TypeError, ValueError):
            window_seconds = 1.0
        window_bytes = max(6400, int(round(16000 * 4 * window_seconds)))
        try:
            partial_seconds = max(0.2, float(cfg.get("audio_partial_flush_seconds", window_seconds)))
        except (TypeError, ValueError):
            partial_seconds = window_seconds
        try:
            min_interval = max(0.0, float(cfg.get("audio_min_interval_ms", 850)) / 1000.0)
        except (TypeError, ValueError):
            min_interval = 0.85
        try:
            frames_per_window = max(1, min(4, int(cfg.get("video_frames_per_window", 1) or 1)))
        except (TypeError, ValueError):
            frames_per_window = 1
        pace_audio = session.transport_kind != "mock_duplex"
        payload: dict = {}
        audio_len = 0
        frames_len = 0
        dropped_frames = 0
        silent_window = False
        sent_frames: list[str] = []
        now = time.monotonic()
        with session.input_lock:
            audio_chunk = None
            audio_input_on = bool(session.inputs.get("audio"))
            video_ready = session.mode == "video" and bool(session.inputs.get("video"))
            last_sent = float(getattr(session, "last_audio_sent_at", 0.0) or 0.0)
            pace_ok = (not pace_audio) or (now - last_sent >= min_interval)
            force = bool(session.inputs.get("force_listen") or session.pending_force_listen)

            if audio_input_on and session.pending_audio:
                started = session.pending_audio_started_at
                if started is None:
                    started = now
                    session.pending_audio_started_at = now
                age = now - started
                full = len(session.pending_audio) >= window_bytes
                partial = age >= partial_seconds
                if (full or partial or force) and pace_ok:
                    take = min(len(session.pending_audio), window_bytes)
                    audio_chunk = bytes(session.pending_audio[:take])
                    del session.pending_audio[:take]
                    session.pending_audio_started_at = now if session.pending_audio else None
            elif not session.pending_audio:
                session.pending_audio_started_at = None

            has_video_work = video_ready and bool(session.pending_frames)
            # Silence-padded appends are always paced (even for Mock) so a sticky
            # force_listen / video-only stream cannot spin at the writer tick rate.
            silence_pace_ok = (now - last_sent >= min_interval)
            if audio_chunk is None and audio_input_on and (force or has_video_work) and silence_pace_ok:
                make_silence = False
                if force:
                    make_silence = True
                elif has_video_work:
                    started_v = session.pending_video_started_at
                    if started_v is None:
                        started_v = now
                        session.pending_video_started_at = now
                    make_silence = (now - started_v) >= partial_seconds
                if make_silence:
                    audio_chunk = b"\x00" * window_bytes
                    silent_window = True

            if audio_chunk is not None:
                payload["audio"] = base64.b64encode(audio_chunk).decode("ascii")
                audio_len = len(audio_chunk)
                if has_video_work:
                    frames = list(session.pending_frames[-frames_per_window:])
                    dropped_frames = max(0, len(session.pending_frames) - len(frames))
                    session.pending_frames.clear()
                    session.pending_video_started_at = None
                    payload["video_frames"] = frames
                    sent_frames = list(frames)
                    frames_len = len(frames)
                    if dropped_frames:
                        session.stats["video_frames_dropped"] += dropped_frames
                if force:
                    payload["force_listen"] = True
                    session.pending_force_listen = False
                max_slice = int(session.config.get("max_slice_nums") or 1)
                if max_slice and (session.mode == "video" or max_slice != 1):
                    payload["max_slice_nums"] = max_slice
        if not payload:
            return False
        with session.lock:
            if session.finalized or session.status != "active":
                return False
            transport = session.transport
        if transport is None:
            return False
        transport.send_input(payload)
        sent_at = time.monotonic()
        with session.lock:
            if audio_len:
                session.last_audio_sent_at = sent_at
            session.stats["appends_sent"] += 1
            session.stats["audio_bytes_forwarded"] += audio_len
            session.stats["video_frames_forwarded"] += frames_len
            if silent_window:
                session.stats["silence_windows_sent"] = session.stats.get("silence_windows_sent", 0) + 1
            session.publish("input.sent", {
                "audio_bytes": audio_len, "video_frames": frames_len,
                "silent": silent_window,
                "force_listen": bool(payload.get("force_listen")),
                "max_slice_nums": payload.get("max_slice_nums"),
            })
        if hasattr(self, "_proactive_live_on_input"):
            try:
                # Feed the live proactive watcher with the real audio window / frames just sent upstream.
                self._proactive_live_on_input(session, audio_chunk, sent_frames, silent_window)
            except Exception:  # noqa: BLE001 - watcher must never break the duplex writer
                pass
        return True

    def _duplex_writer_loop(self, session) -> None:
        cfg = self._duplex_cfg()
        interval = max(0.02, float(cfg.get("flush_interval_ms", 120)) / 1000.0)
        while not session.stop_writer.is_set():
            session.input_event.wait(interval)
            session.input_event.clear()
            if session.stop_writer.is_set() or session.finalized:
                break
            try:
                self._flush_duplex_input(session)
            except Exception as exc:  # noqa: BLE001
                # A send failure is usually a broken upstream socket; route it through
                # the same reconnect path instead of finalizing the whole local session.
                self._handle_duplex_disconnect(session, "error", f"发送 input.append 失败：{exc}")
                if session.finalized:
                    break
                session.stop_writer.wait(0.2)
