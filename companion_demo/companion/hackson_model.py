"""Deskstaff adapter for the resident MiniCPM-o streaming APIs."""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from contextlib import closing
from typing import Iterator
from urllib.parse import urlsplit

from .model_adapters import GenerationCancelled
from .ws_client import WebSocketCancelled, connect_websocket

AXES = ("openness", "conscientiousness", "extraversion", "agreeableness", "emotional_stability")


class ModelBusy(RuntimeError):
    pass


def check_profile(profile: dict) -> dict:
    if not isinstance(profile, dict) or set(profile) != set(AXES):
        raise ValueError("personality 需要完整五维 " + ", ".join(AXES))
    for key, value in profile.items():
        if type(value) not in (float, int) or not 0 <= value <= 1:
            raise ValueError(f"personality.{key} 必须为 0 到 1 的数字")
    return {key: float(profile[key]) for key in AXES}


def _content(message):
    content = message.get("content", "")
    if isinstance(content, str):
        return content, []
    text, images = [], []
    for item in content:
        if item.get("type") == "text":
            text.append(item["text"])
        elif item.get("type") == "image_url":
            url = item["image_url"]["url"]
            prefix, _, data = url.partition(",")
            if prefix not in ("data:image/jpeg;base64", "data:image/png;base64") or len(data) > 950000:
                raise ValueError("图像需要 950000 字符以内的 JPEG 或 PNG data URL")
            base64.b64decode(data, validate=True)
            images.append(data)
        else:
            raise ValueError("不支持的模型输入")
    return "\n".join(text), images


def _inputs(messages: list[dict], role: str):
    """Keep the business rules and current request ahead of optional history."""
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [m for m in messages if m["role"] != "system"]
    if not turns or turns[-1]["role"] != "user":
        raise ValueError("缺少用户消息")
    request, images = _content(turns[-1])
    if role == "memory":
        system += "\n仅返回紧凑的 JSON。本次最多提取一条最重要的新信息，已有记忆不重复。"
    if role == "plan":
        system += "\n请精简 JSON，每步仅填 capability 和 title。"
    # WS accepts 24 pushes and one final text fragment, each up to 512 characters.
    budget = (25 - len(images)) * 512
    if role == "memory" and len(system) + len(request) + 32 > budget:
        # Oldest dialogue first in Deskstaff's transcript. Retain recent evidence.
        request = "[最近主会话对话节选]\n" + request[-(budget - len(system) - 64):]
    history = "\n".join(("用户" if m["role"] == "user" else "助手") + "：" + _content(m)[0]
                        for m in turns[:-1])
    prefix = system.strip() + "\n"
    suffix = "[当前请求]\n" + request.strip()
    if len(prefix) + len(suffix) > budget:
        raise ValueError("本次模型输入超出分块上限，请缩短资料")
    remaining = min(1500, budget - len(prefix) - len(suffix) - 32)
    if history and remaining > 0:
        prefix += "[历史对话，仅供参考]\n" + history[-remaining:] + "\n"
    prompt = prefix + suffix
    return [prompt[i:i + 512] for i in range(0, len(prompt), 512) if prompt[i:i + 512].strip()], images


def _receive(ws, deadline, cancel_event, expected):
    event = json.loads(ws.recv_text(deadline, cancel_event))
    name = event.get("event")
    if name == "busy":
        raise ModelBusy("MiniCPM 正在处理另一会话，请稍后重试")
    if name == "error":
        raise RuntimeError(event.get("message") or "模型推理失败")
    if name not in expected:
        raise RuntimeError(f"意外的模型事件 {name}")
    return event


class HacksonAdapter:
    adapter_name = "HacksonAdapter"
    mode = "local_ws"
    model = "MiniCPM-o-4.5"

    def __init__(self, channel, config):
        self.channel = channel
        cfg = config["model"]
        self.endpoint = cfg[channel]["ws_url"]
        url = urlsplit(self.endpoint)
        if url.scheme != "ws" or url.hostname not in {"127.0.0.1", "localhost", "::1"} or url.username:
            raise ValueError("hackson 仅连接本机 WS 或 SSH 转发端口")
        self.stream_url = cfg[channel].get("stream_url")
        if self.stream_url:
            url = urlsplit(self.stream_url)
            if url.scheme != "http" or url.hostname not in {"127.0.0.1", "localhost", "::1"} or url.username:
                raise ValueError("hackson 仅连接本机 HTTP 或 SSH 转发端口")
        self.timeout = float(cfg[channel]["timeout_seconds"])
        self.profiles = {k: check_profile(v) for k, v in cfg["profiles"].items()}
        self.default_id = config["chief"]["default_persona"]
        if self.default_id not in self.profiles:
            raise ValueError("缺少默认人格向量")

    def meta(self):
        return {"adapter": self.adapter_name, "provider": "hackson", "mode": self.mode,
                "endpoint": self.endpoint, "stream_url": self.stream_url, "model": self.model, "channel": self.channel,
                "api_key_required": False, "api_key_source": "loopback"}

    def stream(self, messages: list[dict], context: dict, cancel_event=None) -> Iterator[str]:
        if cancel_event is not None and cancel_event.is_set():
            raise GenerationCancelled()
        role = context.get("chief_role", "")
        blocks, images = _inputs(messages, role)
        start = {"op": "start", "mode": "fast"}
        if self.channel == "realtime" and role != "plan":
            vector_id = (context.get("persona") or {}).get("persona_vector_id")
            profile = self.profiles[vector_id or context.get("persona_id") or self.default_id]
            start["personality"] = check_profile(context.get("personality", profile))
        limit = context.get("max_new_tokens", 160)
        use_http = limit == 160 and self.stream_url and len(blocks) == 1 and not images and cancel_event is None
        events = (self._sse(start, blocks[0]) if use_http else
                  self._websocket(start, blocks, images, cancel_event, limit))
        with closing(events):
            ready = next(events, None)
            if not ready or ready.get("event") != "ready":
                raise RuntimeError("模型未就绪")
            if "personality" in start and ready.get("personality") != start["personality"]:
                raise RuntimeError("推理端未确认指定人格向量")
            for packet in events:
                if packet.get("event") == "done":
                    context["inference"] = {key: packet.get(key) for key in
                                            ("first_text_ms", "finish_ms", "injection_steps", "finish_reason")}
                    context["inference"].update(personality=ready.get("personality"),
                                                steering=ready.get("steering"),
                                                transport="sse" if use_http else "ws")
                    return
                if packet.get("event") != "delta":
                    raise RuntimeError(packet.get("message") or "模型返回异常")
                if packet.get("text") and packet["text"] not in {"<think>", "</think>"}:
                    yield packet["text"]
        raise RuntimeError("模型连接在 done 前中断")

    def _sse(self, start, text):
        # The HTTP sidecar performs start/finish on the GPU host in one LAN request.
        body = {k: v for k, v in start.items() if k != "op"}
        body["text"] = text
        request = urllib.request.Request(self.stream_url, json.dumps(body).encode(),
                                         {"Content-Type": "application/json", "Accept": "text/event-stream"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                for line in response:
                    if line.startswith(b"data:"):
                        yield json.loads(line[5:])
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code == 409:
                raise ModelBusy("MiniCPM 正在处理另一会话，请稍后重试") from exc
            raise RuntimeError(f"模型流接口 HTTP {exc.code}") from exc

    def _websocket(self, start, blocks, images, cancel_event, limit=160):
        deadline = time.monotonic() + self.timeout
        ws = connect_websocket(self.endpoint, timeout=min(12, self.timeout))
        try:
            ws.send_json(start)
            yield _receive(ws, deadline, cancel_event, {"ready"})
            for jpeg in images:
                ws.send_json({"op": "push", "jpeg": jpeg})
                _receive(ws, deadline, cancel_event, {"ack"})
            for text in blocks[:-1]:
                ws.send_json({"op": "push", "text": text})
                _receive(ws, deadline, cancel_event, {"ack"})
            finish = {"op": "finish", "text": blocks[-1]}
            if limit != 160:
                finish["max_new_tokens"] = limit
            ws.send_json(finish)
            while True:
                yield _receive(ws, deadline, cancel_event, {"delta", "done"})
        except WebSocketCancelled as exc:
            raise GenerationCancelled() from exc
        finally:
            ws.send_close()
            ws.close()
