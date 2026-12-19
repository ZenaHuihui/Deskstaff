"""Remote MiniCPM-o-4.5-Realtime adapter (MAP WebSocket chat mode).

Protocol reference (checked 2026-12-19):
  https://minicpmo45.modelbest.cn/docs/zh/realtime-api/overview/
  Endpoint: wss://api.modelbest.cn/v1/realtime?mode=chat&model=MiniCPM-o-4.5-Realtime
  Auth:     Authorization: Bearer <MAP_API_KEY> in the WebSocket Upgrade request
  Flow:     session.queue_done -> session.init -> session.created
            -> input.append {messages, streaming, generation, tts}
            -> response.output.delta (kind=text) -> response.done

The adapter keeps the same ``stream(messages, context, cancel_event)`` contract
as the other model adapters so the rest of the backend does not depend on the
transport. The API key is read from the environment (``MAP_API_KEY``) and is
never written to logs, SQLite or public status payloads.
"""
from __future__ import annotations

import json
import os
import time
from typing import Iterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .model_adapters import GenerationCancelled
from .ws_client import (
    WebSocketCancelled,
    WebSocketClosed,
    WebSocketError,
    WebSocketTimeout,
    connect_websocket,
)

DEFAULT_WS_URL = "wss://api.modelbest.cn/v1/realtime?mode=chat&model=MiniCPM-o-4.5-Realtime"
DEFAULT_MODEL = "MiniCPM-o-4.5-Realtime"
DEFAULT_KEY_ENVS = ("MAP_API_KEY", "MINICPM_API_KEY", "CPM_API_KEY")

PROVIDER_ALIASES = {
    "minicpm_realtime",
    "cpm_realtime",
    "modelbest_realtime",
    "map_realtime",
    "minicpm_o_realtime",
}


def _clean_ws_url(url: str) -> str:
    """Return a display-safe URL with any accidental secret query params removed."""
    try:
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                 if k.lower() not in {"api_key", "key", "token", "access_token"}]
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
    except Exception:  # noqa: BLE001
        return url


def _key_env_names(cfg: dict) -> list[str]:
    raw = cfg.get("api_key_env") or list(DEFAULT_KEY_ENVS)
    if isinstance(raw, str):
        names = [part.strip() for part in raw.replace(",", " ").split() if part.strip()]
    elif isinstance(raw, (list, tuple)):
        names = [str(item).strip() for item in raw if str(item).strip()]
    else:
        names = list(DEFAULT_KEY_ENVS)
    for fallback in DEFAULT_KEY_ENVS:
        if fallback not in names:
            names.append(fallback)
    return names


def resolve_api_key(cfg: dict) -> tuple[str, str]:
    """Return (key, source). Source is an env var name, 'config' or 'none'."""
    candidates = []
    explicit = str(cfg.get("api_key") or "").strip()
    if explicit and explicit.lower() not in {"local", "none", "null", "your_api_key", "placeholder"}:
        candidates.append((explicit, "config"))
    for name in _key_env_names(cfg):
        value = os.environ.get(name, "").strip()
        if value:
            candidates.append((value, name))
    if not candidates:
        return "", "none"
    return candidates[0]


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


def _flatten_messages(messages: list[dict]) -> list[dict]:
    """Convert internal chat messages into Chat-mode ``{role, content}`` strings."""
    out: list[dict] = []
    for message in messages or []:
        role = str(message.get("role", "user"))
        if role not in {"system", "user", "assistant"}:
            role = "user" if role == "tool" else "user"
        content = message.get("content", "")
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict):
                    if item.get("type") in {"text", "input_text", "output_text"} or "text" in item:
                        parts.append(str(item.get("text", "")))
                    elif item.get("type") == "image_url":
                        parts.append("（图片输入已省略：当前 chat 模式仅发送文本）")
            content = "\n".join(part for part in parts if part)
        content = str(content if content is not None else "")
        if not content.strip() and role != "assistant":
            continue
        # Some chat templates only keep the first system message; merge consecutive ones.
        if out and out[-1]["role"] == role and role == "system":
            out[-1]["content"] += "\n\n" + content
        else:
            out.append({"role": role, "content": content})
    return out


class MiniCPMRealtimeAdapter:
    """Streams chat completions through the MAP Realtime WebSocket API."""

    adapter_name = "minicpm_realtime"
    mode = "remote"

    def __init__(self, channel: str, cfg: dict):
        self.channel = channel
        self.cfg = dict(cfg or {})
        mode = str(self.cfg.get("api_mode") or "chat").lower()
        self.api_mode = mode
        if mode != "chat":
            raise ValueError("MiniCPMRealtimeAdapter 仅实现 mode=chat 的文本对话；video/audio 双工请使用专用客户端")
        ws_url = str(self.cfg.get("ws_url") or self.cfg.get("url") or "").strip()
        if not ws_url:
            model = str(self.cfg.get("model") or DEFAULT_MODEL)
            ws_url = f"wss://api.modelbest.cn/v1/realtime?{urlencode({'mode': 'chat', 'model': model})}"
        self.ws_url = ws_url
        self.endpoint = _clean_ws_url(ws_url)
        self.model = str(self.cfg.get("model") or DEFAULT_MODEL)
        self.key_env_names = _key_env_names(self.cfg)
        self.timeout = float(self.cfg.get("timeout_seconds", 90))
        self.connect_timeout = float(self.cfg.get("connect_timeout_seconds", 15))
        self.max_queue_wait = float(self.cfg.get("max_queue_wait_seconds", 120))
        self.max_tokens = max(1, int(self.cfg.get("max_tokens", 512)))
        self.tts_enabled = bool(self.cfg.get("tts_enabled", False))
        self.extra_generation = dict(self.cfg.get("extra_generation") or {})
        if "length_penalty" in self.cfg and "length_penalty" not in self.extra_generation:
            self.extra_generation["length_penalty"] = self.cfg["length_penalty"]
        self.extra_init_payload = dict(self.cfg.get("extra_init_payload") or {})
        self.last_queue: dict | None = None
        self.last_session_id = ""
        self.last_usage: dict | None = None

    # ------------------------------------------------------------------ meta
    def api_key_state(self) -> dict:
        key, source = resolve_api_key(self.cfg)
        return {
            "api_key_configured": bool(key),
            "api_key_source": source,
            "api_key_env": self.key_env_names[0],
        }

    def _require_api_key(self) -> str:
        key, source = resolve_api_key(self.cfg)
        if not key:
            raise RuntimeError(
                f"未配置 MiniCPM-o Realtime API Key：请设置环境变量 {self.key_env_names[0]}"
                "（或 config 中 model.realtime.api_key）"
            )
        self._key_source = source
        return key

    def meta(self) -> dict:
        state = self.api_key_state()
        return {
            "provider": "minicpm_realtime",
            "adapter": self.adapter_name,
            "mode": self.mode,
            "model": self.model,
            "endpoint": self.endpoint,
            "channel": self.channel,
            "api_mode": self.api_mode,
            **state,
        }

    # ---------------------------------------------------------------- stream
    def _recv_event(self, ws, deadline: float, cancel_event) -> dict:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise GenerationCancelled()
            try:
                raw = ws.recv_text(deadline=deadline, cancel_event=cancel_event)
            except WebSocketCancelled as exc:
                raise GenerationCancelled() from exc
            except WebSocketTimeout as exc:
                raise RuntimeError("MiniCPM-o Realtime API 响应超时") from exc
            except WebSocketClosed as exc:
                raise RuntimeError(f"MiniCPM-o Realtime API 连接关闭：{exc}") from exc
            except WebSocketError as exc:
                raise RuntimeError(f"MiniCPM-o Realtime API 读取失败：{exc}") from exc
            try:
                event = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"MiniCPM-o Realtime API 返回了非 JSON 消息：{raw[:160]}") from exc
            if not isinstance(event, dict):
                raise RuntimeError("MiniCPM-o Realtime API 事件必须是 JSON 对象")
            return event

    def stream(self, messages: list[dict], context: dict, cancel_event=None) -> Iterator[str]:
        key = self._require_api_key()
        if cancel_event is not None and cancel_event.is_set():
            raise GenerationCancelled()
        converted = _flatten_messages(messages)
        if not converted:
            raise RuntimeError("MiniCPM Realtime 请求缺少 messages")
        headers = {"Authorization": f"Bearer {key}"}
        try:
            ws = connect_websocket(self.ws_url, headers=headers, timeout=self.connect_timeout)
        except WebSocketError as exc:
            raise RuntimeError(f"无法连接 MiniCPM-o Realtime API：{exc}") from exc

        done = False
        yielded = False
        try:
            # 1) wait for scheduling/queue allocation
            queue_deadline = time.monotonic() + self.max_queue_wait
            while True:
                event = self._recv_event(ws, queue_deadline, cancel_event)
                etype = event.get("type")
                if etype in {"session.queued", "session.queue_update"}:
                    self.last_queue = {
                        "position": event.get("position"),
                        "estimated_wait_s": event.get("estimated_wait_s"),
                        "queue_length": event.get("queue_length"),
                        "ticket_id": event.get("ticket_id"),
                    }
                    continue
                if etype == "session.queue_done":
                    break
                if etype in {"error", "session.error"}:
                    raise RuntimeError(f"MiniCPM-o Realtime API 错误：{_event_error_text(event)}")
                if etype == "session.created":
                    # tolerate non-standard servers that skip queue_done
                    self.last_session_id = str(event.get("session_id") or "")
                    break
                # Other events before init are ignored.

            if not self.last_session_id:
                init_payload = dict(self.extra_init_payload)
                ws.send_json({"type": "session.init", "payload": init_payload})
                init_deadline = time.monotonic() + self.connect_timeout
                while True:
                    event = self._recv_event(ws, init_deadline, cancel_event)
                    etype = event.get("type")
                    if etype == "session.created":
                        self.last_session_id = str(event.get("session_id") or "")
                        break
                    if etype in {"error", "session.error"}:
                        raise RuntimeError(f"MiniCPM-o Realtime API 初始化失败：{_event_error_text(event)}")
                    if etype == "session.closed":
                        raise RuntimeError("MiniCPM-o Realtime API 在会话创建前关闭")

            generation = {"max_new_tokens": self.max_tokens}
            generation.update(self.extra_generation)
            input_payload = {
                "messages": converted,
                "streaming": True,
                "generation": generation,
                "tts": {"enabled": self.tts_enabled},
            }
            ws.send_json({"type": "input.append", "input": input_payload})

            read_deadline = time.monotonic() + self.timeout
            while True:
                event = self._recv_event(ws, read_deadline, cancel_event)
                etype = event.get("type")
                if etype == "response.output.delta":
                    kind = event.get("kind") or "text"
                    if kind == "text":
                        text = event.get("text")
                        if isinstance(text, str) and text:
                            yielded = True
                            yield text
                    elif kind == "listen":
                        continue
                    elif kind == "audio":
                        continue
                elif etype == "response.done":
                    text = event.get("text")
                    if not yielded and isinstance(text, str) and text:
                        yielded = True
                        yield text
                    self.last_usage = event.get("metrics") or None
                    done = True
                    break
                elif etype in {"error", "session.error"}:
                    raise RuntimeError(f"MiniCPM-o Realtime API 错误：{_event_error_text(event)}")
                elif etype == "session.closed":
                    if not done:
                        raise RuntimeError("MiniCPM-o Realtime API 会话在响应完成前关闭")
                    break
                # session.queued / queue_update / unknown events are ignored once running.
        except GenerationCancelled:
            raise
        finally:
            try:
                ws.send_json({"type": "session.close", "reason": "user_stop"})
                ws.send_close()
            except Exception:  # noqa: BLE001
                pass
            ws.close()


def build_minicpm_adapter(channel: str, config: dict) -> MiniCPMRealtimeAdapter:
    """Build an adapter from ``model.realtime`` (and overlay ``model.offline`` for offline)."""
    model_cfg = config.get("model") or {}
    base = dict(model_cfg.get("realtime") or {})
    if channel == "offline":
        base.update(model_cfg.get("offline") or {})
    return MiniCPMRealtimeAdapter(channel, base)


def is_minicpm_provider(provider: str) -> bool:
    return str(provider or "").lower() in PROVIDER_ALIASES
