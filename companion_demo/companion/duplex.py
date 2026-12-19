"""MiniCPM-o-4.5-Realtime audio/video full-duplex transports.

Protocol reference checked 2026-12-19 (MiniCPM-o Realtime API overview):
* endpoint: wss://api.modelbest.cn/v1/realtime?mode={audio|video}&model=MiniCPM-o-4.5-Realtime
* auth:     Authorization: Bearer <MAP_API_KEY> on the WebSocket Upgrade request
* init:     session.queue_done -> session.init {payload:{system_prompt, config, voice}}
            -> session.created
* input:    input.append {audio: base64(f32le PCM 16k mono), video_frames: [base64 JPEG],
            force_listen, max_slice_nums}   (video_frames only in mode=video)
* output:   response.output.delta {kind: listen|text|audio}; audio is base64
            f32le PCM 24k mono; session.closed
* limits:   audio session 600s, video session 300s (enforced by the session manager)

A deterministic local Mock transport is included for zero-key demos/tests; it
marks every output event with ``mock: true``.
"""
from __future__ import annotations

import base64
import json
import math
import struct
import threading
import time
import uuid

from .remote_model import resolve_api_key
from .ws_client import (
    WebSocketCancelled,
    WebSocketClosed,
    WebSocketError,
    WebSocketTimeout,
    connect_websocket,
)


class DuplexTransportError(RuntimeError):
    pass


def _event_error_text(event: dict) -> str:
    err = event.get("error")
    if isinstance(err, dict):
        msg = err.get("message") or err.get("detail") or json.dumps(err, ensure_ascii=False)
        code = err.get("code")
        return f"{code}: {msg}" if code else str(msg)
    if err:
        return str(err)
    for key in ("message", "detail", "reason"):
        if event.get(key):
            return str(event[key])
    return json.dumps(event, ensure_ascii=False)[:300]


class MiniCPMDuplexTransport:
    """Persistent full-duplex WebSocket connection to the MAP Realtime API."""

    kind = "minicpm_duplex"

    def __init__(self, mode: str, cfg: dict, init_payload: dict, on_event, on_closed):
        self.mode = str(mode)
        self.cfg = dict(cfg or {})
        self.init_payload = dict(init_payload or {})
        self.on_event = on_event
        self.on_closed = on_closed
        template = str(self.cfg.get("ws_url_template") or
                       "wss://api.modelbest.cn/v1/realtime?mode={mode}&model=MiniCPM-o-4.5-Realtime")
        self.ws_url = template.format(mode=self.mode)
        self.connect_timeout = float(self.cfg.get("connect_timeout_seconds", 20))
        self.max_queue_wait = float(self.cfg.get("max_queue_wait_seconds", 180))
        self._ws = None
        self._closed = threading.Event()
        self._reader: threading.Thread | None = None
        self.remote_session_id = ""
        self.backend_mode = "full_duplex"

    def _recv_during_init(self, deadline: float) -> dict:
        raw = self._ws.recv_text(deadline=deadline)
        try:
            event = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DuplexTransportError(f"MiniCPM-o Realtime API 返回了非 JSON 消息：{raw[:160]}") from exc
        if not isinstance(event, dict):
            raise DuplexTransportError("MiniCPM-o Realtime API 事件必须是 JSON 对象")
        return event

    def start(self) -> None:
        key, _source = resolve_api_key(self.cfg)
        if not key:
            env_name = self.cfg.get("api_key_env") or "MAP_API_KEY"
            raise DuplexTransportError(f"未配置 MiniCPM-o Realtime API Key：请设置环境变量 {env_name}")
        try:
            ws = connect_websocket(self.ws_url, headers={"Authorization": f"Bearer {key}"},
                                   timeout=self.connect_timeout)
        except WebSocketError as exc:
            raise DuplexTransportError(f"无法连接 MiniCPM-o Realtime API：{exc}") from exc
        try:
            ws.send_timeout_seconds = max(5.0, float(self.cfg.get("send_timeout_seconds", 60)))
            ws.frame_timeout_seconds = max(10.0, float(self.cfg.get("frame_timeout_seconds", 60)))
        except (TypeError, ValueError):
            pass
        self._ws = ws
        created = None
        try:
            queue_deadline = time.monotonic() + self.max_queue_wait
            while True:
                try:
                    event = self._recv_during_init(queue_deadline)
                except WebSocketTimeout as exc:
                    raise DuplexTransportError("等待 Realtime 队列分配超时") from exc
                except WebSocketClosed as exc:
                    raise DuplexTransportError(f"Realtime 连接在排队期间关闭：{exc}") from exc
                etype = event.get("type")
                if etype in {"session.queued", "session.queue_update", "session.queue_done"}:
                    self.on_event(event)
                    if etype == "session.queue_done":
                        break
                    continue
                if etype in {"error", "session.error"}:
                    raise DuplexTransportError(f"MiniCPM-o Realtime API 错误：{_event_error_text(event)}")
                if etype == "session.created":
                    created = event
                    self.on_event(event)
                    break
                # ignore unrelated events during queue wait

            if created is None:
                ws.send_json({"type": "session.init", "payload": self.init_payload})
                init_deadline = time.monotonic() + self.connect_timeout
                while True:
                    try:
                        event = self._recv_during_init(init_deadline)
                    except WebSocketTimeout as exc:
                        raise DuplexTransportError("等待 session.created 超时") from exc
                    except WebSocketClosed as exc:
                        raise DuplexTransportError(f"Realtime 连接在初始化期间关闭：{exc}") from exc
                    etype = event.get("type")
                    if etype == "session.created":
                        created = event
                        self.on_event(event)
                        break
                    if etype in {"error", "session.error"}:
                        raise DuplexTransportError(f"MiniCPM-o Realtime API 初始化失败：{_event_error_text(event)}")
                    if etype == "session.closed":
                        raise DuplexTransportError("MiniCPM-o Realtime API 在会话创建前关闭")
        except Exception:
            try:
                ws.close()
            except Exception:  # noqa: BLE001
                pass
            raise
        self.remote_session_id = str((created or {}).get("session_id") or "")
        self.backend_mode = str((created or {}).get("mode") or "full_duplex")
        self._reader = threading.Thread(target=self._read_loop, daemon=True,
                                        name=f"duplex-reader-{self.remote_session_id[-6:] or uuid.uuid4().hex[:4]}")
        self._reader.start()

    def _read_loop(self) -> None:
        while not self._closed.is_set():
            try:
                raw = self._ws.recv_text(deadline=time.monotonic() + 0.5, cancel_event=self._closed)
            except WebSocketCancelled:
                break
            except WebSocketTimeout:
                continue
            except WebSocketClosed as exc:
                if not self._closed.is_set():
                    self._closed.set()
                    self.on_closed("closed", str(exc))
                break
            except Exception as exc:  # noqa: BLE001
                if not self._closed.is_set():
                    self._closed.set()
                    self.on_closed("error", f"{type(exc).__name__}: {exc}")
                break
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                if not self._closed.is_set():
                    self._closed.set()
                    self.on_closed("error", "Realtime 返回了非 JSON 消息")
                break
            if not isinstance(event, dict):
                continue
            etype = event.get("type")
            self.on_event(event)
            if etype == "session.closed":
                if not self._closed.is_set():
                    self._closed.set()
                    self.on_closed("closed", str(event.get("reason") or "session.closed"))
                break

    def send_input(self, input_payload: dict) -> None:
        if self._closed.is_set() or self._ws is None:
            raise DuplexTransportError("双工会话已关闭，无法发送输入")
        try:
            self._ws.send_json({"type": "input.append", "input": input_payload})
        except Exception as exc:  # noqa: BLE001
            raise DuplexTransportError(f"发送 input.append 失败：{exc}") from exc

    def close(self, reason: str = "user_stop") -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.send_json({"type": "session.close", "reason": str(reason or "user_stop")})
                ws.send_close()
            except Exception:  # noqa: BLE001
                pass
            ws.close()


class MockDuplexTransport:
    """Deterministic simulated duplex backend for the zero-key console and tests."""

    kind = "mock_duplex"

    def __init__(self, mode: str, cfg: dict, init_payload: dict, on_event, on_closed):
        self.mode = str(mode)
        self.cfg = dict(cfg or {})
        self.init_payload = dict(init_payload or {})
        self.on_event = on_event
        self.on_closed = on_closed
        self.remote_session_id = ""
        self.backend_mode = "full_duplex"
        self._closed = threading.Event()
        self._lock = threading.Lock()
        self._input_count = 0

    def _emit_output(self, event: dict) -> None:
        if self._closed.is_set():
            return
        try:
            self.on_event(event)
        except Exception:  # noqa: BLE001
            pass

    def start(self) -> None:
        self.remote_session_id = "mock_" + uuid.uuid4().hex[:10]
        self.on_event({
            "type": "session.created", "session_id": self.remote_session_id,
            "mode": "full_duplex", "mock": True, "metrics": {"mock": True},
        })

    def send_input(self, input_payload: dict) -> None:
        if self._closed.is_set():
            raise DuplexTransportError("Mock 双工会话已关闭")
        with self._lock:
            self._input_count += 1
            count = self._input_count
        audio_b64 = str(input_payload.get("audio") or "")
        frames = input_payload.get("video_frames") or []
        audio_bytes = 0
        if audio_b64:
            try:
                audio_bytes = len(base64.b64decode(audio_b64))
            except Exception:  # noqa: BLE001
                audio_bytes = 0
        if count == 1 and not input_payload.get("force_listen"):
            self._emit_output({"type": "response.output.delta", "kind": "listen", "mock": True,
                               "metrics": {"mock": True}})
            return
        text = (f"（Mock 双工模拟，非真实模型输出）已收到第 {count} 次输入："
                f"音频 {audio_bytes} 字节、视频帧 {len(frames)} 帧。")
        self._emit_output({"type": "response.output.delta", "kind": "text", "text": text,
                           "response_id": f"mock_resp_{count}", "input_id": f"mock_in_{count}",
                           "mock": True, "metrics": {"mock": True}})
        # 0.08s of a quiet 440Hz-ish tone at 24 kHz f32le mono, so clients can exercise PCM decoding/playback.
        samples = []
        for index in range(1920):
            samples.append(0.02 * math.sin(2 * 3.1415926 * 440 * index / 24000))
        audio = base64.b64encode(struct.pack(f"<{len(samples)}f", *samples)).decode("ascii")
        self._emit_output({"type": "response.output.delta", "kind": "audio", "audio": audio,
                           "response_id": f"mock_resp_{count}", "input_id": f"mock_in_{count}",
                           "mock": True, "metrics": {"mock": True}})

    def close(self, reason: str = "user_stop") -> None:
        self._closed.set()
