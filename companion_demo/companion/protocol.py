"""Incremental parser for the CPM-o companion output protocol.

The application layer asks the model to answer with a small markup protocol:

    <listen reason="..."/>
    <trigger type="proactive" intent="focus_support"
             confidence="0.86" urgency="0.42" reason="..."/>
    <speak tone="warm">自然语言回复</speak>

Tags and speech may be split at arbitrary character boundaries by a streaming
model. This parser keeps the minimum unresolved suffix and emits typed events
as soon as they become unambiguous. Plain text without any tags is accepted as
speech for robustness against models that ignore the markup instruction.
"""
from __future__ import annotations

import re
from typing import Iterable

_TAG_RE = re.compile(r"^<\s*([a-zA-Z][\w-]*)(.*?)(/?)>$", re.S)
_ATTR_RE = re.compile(r"([\w-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.S)
_FLOAT_ATTRS = {"confidence", "urgency"}

DEFAULT_TRIGGER = {
    "type": "proactive",
    "intent": "unspecified",
    "confidence": 0.7,
    "urgency": 0.5,
    "reason": "",
}


def parse_attributes(raw: str) -> dict:
    attrs: dict = {}
    for name, double, single in _ATTR_RE.findall(raw or ""):
        value = double if double != "" else single
        if name in _FLOAT_ATTRS:
            try:
                attrs[name] = max(0.0, min(1.0, float(value)))
            except (TypeError, ValueError):
                attrs[name] = DEFAULT_TRIGGER.get(name, 0.0)
        else:
            attrs[name] = value
    return attrs


def normalize_trigger(attrs: dict) -> dict:
    trigger = dict(DEFAULT_TRIGGER)
    trigger.update(attrs or {})
    trigger["type"] = str(trigger.get("type") or "proactive").lower()
    trigger["intent"] = str(trigger.get("intent") or "unspecified")
    for name in ("confidence", "urgency"):
        try:
            trigger[name] = max(0.0, min(1.0, float(trigger.get(name, DEFAULT_TRIGGER[name]))))
        except (TypeError, ValueError):
            trigger[name] = DEFAULT_TRIGGER[name]
    trigger["reason"] = str(trigger.get("reason") or "")
    return trigger


class StreamProtocolParser:
    """Stateful incremental parser. Feed arbitrary chunks, then call finish()."""

    def __init__(self) -> None:
        self.buffer = ""
        self.in_speak = False
        self.tone = "warm"
        self.saw_structured_tag = False

    @staticmethod
    def _is_delta_prefix(text: str) -> bool:
        return "</speak>".startswith(text.lower())

    def _parse_open_tag(self, token: str, out: list[dict]) -> None:
        match = _TAG_RE.match(token)
        if not match:
            return
        name = match.group(1).lower()
        attr_raw = match.group(2)
        attrs = parse_attributes(attr_raw)
        self.saw_structured_tag = True
        if name == "listen":
            out.append({"kind": "listen", "reason": str(attrs.get("reason") or "")})
        elif name == "trigger":
            out.append({"kind": "trigger", "trigger": normalize_trigger(attrs)})
        elif name == "speak":
            self.in_speak = True
            self.tone = str(attrs.get("tone") or attrs.get("emotion") or "warm")
            out.append({"kind": "speak_start", "tone": self.tone})

    def _drain(self, out: list[dict], final: bool) -> None:
        while self.buffer:
            if self.in_speak:
                lower = self.buffer.lower()
                idx = lower.find("</speak>")
                if idx >= 0:
                    text = self.buffer[:idx]
                    if text:
                        out.append({"kind": "speech_delta", "text": text})
                    self.buffer = self.buffer[idx + len("</speak>"):]
                    self.in_speak = False
                    out.append({"kind": "speak_end"})
                    continue
                if final:
                    if self.buffer:
                        out.append({"kind": "speech_delta", "text": self.buffer})
                    self.buffer = ""
                    self.in_speak = False
                    out.append({"kind": "speak_end"})
                    continue
                hold = 0
                for size in range(min(len(self.buffer), len("</speak>") - 1), 0, -1):
                    if self._is_delta_prefix(self.buffer[-size:]):
                        hold = size
                        break
                emit_len = len(self.buffer) - hold
                if emit_len > 0:
                    out.append({"kind": "speech_delta", "text": self.buffer[:emit_len]})
                    self.buffer = self.buffer[emit_len:]
                break

            idx = self.buffer.find("<")
            if idx < 0:
                text = self.buffer
                self.buffer = ""
                if text and (final or text.strip()):
                    out.append({"kind": "speech_delta", "text": text})
                break

            if idx > 0:
                prefix = self.buffer[:idx]
                self.buffer = self.buffer[idx:]
                if prefix.strip():
                    out.append({"kind": "speech_delta", "text": prefix})
                continue

            end = self.buffer.find(">")
            if end < 0:
                if final:
                    token = self.buffer
                    self.buffer = ""
                    if not re.match(r"^<\s*/?[a-zA-Z][\w-]*", token):
                        out.append({"kind": "speech_delta", "text": token})
                break
            token = self.buffer[:end + 1]
            self.buffer = self.buffer[end + 1:]
            if token.startswith("</"):
                continue
            self._parse_open_tag(token, out)

    def feed(self, chunk: str) -> list[dict]:
        if chunk:
            self.buffer += chunk
        out: list[dict] = []
        self._drain(out, final=False)
        return out

    def finish(self) -> list[dict]:
        out: list[dict] = []
        self._drain(out, final=True)
        if self.in_speak:
            # Everything inside <speak> may already have been emitted by feed();
            # the empty buffer still needs its closing event.
            self.in_speak = False
            out.append({"kind": "speak_end"})
        return out


def make_chunks(text: str, sizes: Iterable[int] | None = None) -> list[str]:
    """Split protocol text at deliberately awkward boundaries for replay/tests."""
    size_list = list(sizes or [5, 3, 9, 4, 11, 6, 13, 7, 4, 10])
    chunks: list[str] = []
    index = 0
    step = 0
    while index < len(text):
        size = max(1, int(size_list[step % len(size_list)]))
        chunks.append(text[index:index + size])
        index += size
        step += 1
    return chunks


def parse_protocol_chunks(chunks: list[str]) -> dict:
    parser = StreamProtocolParser()
    chunk_rows: list[dict] = []
    all_events: list[dict] = []
    for index, chunk in enumerate(chunks):
        events = parser.feed(chunk)
        chunk_rows.append({"index": index, "text": chunk, "events": events})
        all_events.extend(events)
    tail = parser.finish()
    if tail:
        chunk_rows.append({"index": len(chunks), "text": "", "events": tail})
        all_events.extend(tail)
    summary = summarize_events(all_events)
    return {"chunks": chunk_rows, "events": all_events, "summary": summary}


def summarize_events(events: list[dict]) -> dict:
    listens = [event for event in events if event.get("kind") == "listen"]
    triggers = [event for event in events if event.get("kind") == "trigger"]
    speech = "".join(event.get("text", "") for event in events if event.get("kind") == "speech_delta")
    tones = [event.get("tone") for event in events if event.get("kind") == "speak_start"]
    return {
        "listens": listens,
        "triggers": triggers,
        "speech": speech,
        "tone": tones[0] if tones else "",
        "event_count": len(events),
        "structured": any(event.get("kind") in {"listen", "trigger", "speak_start"} for event in events),
    }


def parse_protocol(raw: str) -> dict:
    return parse_protocol_chunks(make_chunks(raw))
