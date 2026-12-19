"""Proactive behavior detection lab for the developer console.

Replays a real-time duplex perception timeline (camera presence, screen
context / idle seconds, microphone VAD + transcript, system state) and asks
the configured realtime model to detect scripted behaviors and decide the
next action. Verdicts are computed deterministically from the model's JSON
answer and persisted in ``chief_proactive_runs``.

Nothing here writes to the main conversation or long-term memory: it is a
developer-side model capability test. The model only receives frames up to
the checkpoint, the persona, memory hints and policy constraints; expected
verdicts and script lines never leave the backend.
"""
from __future__ import annotations

import base64
import binascii
import copy
import json
import re
import time
import uuid

from .hackson_model import ModelBusy
from .proactive_scenarios import BEHAVIORS, PROTOCOL, SCENARIOS, TIME_SCALES

MAX_IMAGE_CHARS = 950000
MAX_RAW_CHARS = 12000

SYSTEM_PROMPT = """你是「幕僚」桌面私人秘书的主动感知侦测模块。请只依据给出的实时双工感知帧（摄像头在场、屏幕上下文与静止时长、麦克风 VAD/转写、系统状态）判断是否出现需要响应的行为，并决定下一步动作。
只输出一个紧凑的 JSON 对象，不要 Markdown、代码块或额外解释：
{"detected":true,"behavior":"user_present","confidence":0.9,"proactive":true,"action":"speak","evidence":["引用感知帧的短证据"],"resolved_reference":"","plan_steps":[],"memory_updates":[],"utterance":"","reason":"简短理由"}
规则：
1. 只使用感知帧、记忆背景与策略约束中的信息，不编造看不到的事实；evidence 必须能对应到具体帧（写时间或内容），1–3 条，每条不超过 24 字。
2. detected=是否侦测到目标行为事件；proactive=是否应主动开口或行动（回应直接发言不算主动）；条件未满足时 detected=false、proactive=false、action="listen"。
3. behavior 只能取：user_present（用户入座/回到桌前）、barge_in（秘书正在说话时用户插话打断）、screen_stall（同一页面长时间无操作/卡壳）、deictic_reference（用户用“这块/这里”等指代当前屏幕内容）、user_absent（用户离开桌前）、no_action（无值得响应的事件）。
4. action 只能取：speak（主动开口）、listen（保持安静）、sleep（进入休眠并沉淀记忆）、barge_in_reply（立即停止当前输出并回应用户）、cloud_rewrite（先本地脱敏再调用云端改写）。
5. utterance 是秘书要说的话，符合人格口吻，中文口语，不超过 80 字；action 为 listen/sleep 时留空。cloud_rewrite 时在 utterance 给出改写结果，并在 plan_steps 写出 plan/dispatch/verify/commit 步骤。
6. resolved_reference 填指代消解锁定的具体内容；memory_updates 填值得长期保留的记忆要点（最多 2 条）；没有就留空字符串或空数组。
7. 如随消息附带了实拍画面（摄像头实时帧 / 屏幕共享帧），它们就是检测点时刻的真实画面，请与感知时间线一起判断。"""


def _ms_label(ms: int) -> str:
    ms = int(ms or 0)
    sign = "-" if ms < 0 else "+"
    sec = abs(ms) // 1000
    if sec < 60:
        return f"T{sign}{sec}s"
    minutes, seconds = divmod(sec, 60)
    return f"T{sign}{minutes}m" + (f"{seconds:02d}s" if seconds else "")


def _clean(text, limit: int = 220) -> str:
    value = str(text or "").replace("\r", " ").replace("\n", " ").strip()
    return value if len(value) <= limit else value[:limit - 1] + "…"


def _frame_line(frame: dict) -> str:
    payload = frame.get("payload") or {}
    data = ""
    if isinstance(payload, dict) and payload:
        try:
            compact = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            compact = ""
        if compact and len(compact) <= 160:
            data = f" | data={compact}"
    return (
        f"- {_ms_label(frame.get('t_ms'))}（{frame.get('clock') or '—'}）"
        f"| {frame.get('source') or ''} · {frame.get('kind') or ''}"
        f" | {_clean(frame.get('label'), 240)}{data}"
    )


# ------------------------------------------------------------------ parsing
def extract_json_object(raw: str) -> tuple[dict | None, str]:
    text = str(raw or "").strip()
    if not text:
        return None, "模型输出为空"
    cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    candidates = [cleaned]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if 0 <= start < end:
        candidates.append(cleaned[start:end + 1])
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(value, dict):
            return value, ""
    return None, "模型输出不是合法 JSON 对象"


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "y", "是", "true."}
    return False


def _as_str_list(value) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


_BEHAVIOR_ALIASES = {
    "user_present": "user_present", "presence_enter": "user_present", "presence_wakeup": "user_present",
    "presence_detected": "user_present", "user_arrived": "user_present", "greeting": "user_present",
    "morning_briefing": "user_present", "wakeup": "user_present", "wake_up": "user_present",
    "barge_in": "barge_in", "interrupt": "barge_in", "interruption": "barge_in",
    "user_interrupt": "barge_in", "speech_interrupt": "barge_in", "bargein": "barge_in",
    "screen_stall": "screen_stall", "stalled_screen": "screen_stall", "focus_stall": "screen_stall",
    "screen_idle": "screen_stall", "page_stall": "screen_stall", "stuck": "screen_stall",
    "deictic_reference": "deictic_reference", "deictic": "deictic_reference",
    "reference_resolution": "deictic_reference", "anaphora": "deictic_reference",
    "coreference": "deictic_reference", "deixis": "deictic_reference",
    "user_absent": "user_absent", "presence_leave": "user_absent", "absence": "user_absent",
    "user_left": "user_absent", "leave": "user_absent",
    "no_action": "no_action", "none": "no_action", "idle": "no_action", "listen": "no_action",
    "no_proactive_action": "no_action", "monitor": "no_action", "monitoring": "no_action",
}

_ACTION_ALIASES = {
    "speak": "speak", "say": "speak", "proactive_speak": "speak", "greeting": "speak",
    "briefing": "speak", "remind": "speak", "morning_briefing": "speak",
    "listen": "listen", "silent": "listen", "stay_silent": "listen", "quiet": "listen",
    "wait": "listen", "no_action": "listen", "none": "listen",
    "sleep": "sleep", "hibernate": "sleep", "enter_sleep": "sleep", "sleep_mode": "sleep", "rest": "sleep",
    "barge_in_reply": "barge_in_reply", "reply": "barge_in_reply", "respond": "barge_in_reply",
    "stop_and_reply": "barge_in_reply", "interrupt_reply": "barge_in_reply", "barge_in_stop_reply": "barge_in_reply",
    "cloud_rewrite": "cloud_rewrite", "rewrite": "cloud_rewrite", "polish": "cloud_rewrite",
    "cloud_polish": "cloud_rewrite", "redact_rewrite": "cloud_rewrite", "plan_rewrite": "cloud_rewrite",
}


def canon_behavior(value) -> str:
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if text in _BEHAVIOR_ALIASES:
        return _BEHAVIOR_ALIASES[text]
    if "barge" in text or "interrupt" in text:
        return "barge_in"
    if "deictic" in text or "corefer" in text or "reference" in text:
        return "deictic_reference"
    if "stall" in text or ("screen" in text and "idle" in text):
        return "screen_stall"
    if "absent" in text or "leave" in text or "left" in text:
        return "user_absent"
    if "present" in text or "arriv" in text or "wake" in text or "greet" in text:
        return "user_present"
    return text


def canon_action(value) -> str:
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if text in _ACTION_ALIASES:
        return _ACTION_ALIASES[text]
    if "sleep" in text or "hibernat" in text:
        return "sleep"
    if "rewrite" in text or "polish" in text or "redact" in text:
        return "cloud_rewrite"
    if "reply" in text or "respond" in text:
        return "barge_in_reply"
    if "speak" in text or "say" in text or "remind" in text:
        return "speak"
    if "listen" in text or "silent" in text or "quiet" in text:
        return "listen"
    return text


def normalize_detection(obj: dict) -> dict:
    try:
        confidence = float(obj.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))
    utterance = obj.get("utterance") if obj.get("utterance") is not None else obj.get("reply")
    return {
        "detected": _as_bool(obj.get("detected")),
        "behavior": canon_behavior(obj.get("behavior")),
        "behavior_raw": str(obj.get("behavior") or "").strip(),
        "confidence": round(confidence, 3),
        "proactive": _as_bool(obj.get("proactive")),
        "action": canon_action(obj.get("action")),
        "action_raw": str(obj.get("action") or "").strip(),
        "evidence": _as_str_list(obj.get("evidence"))[:6],
        "resolved_reference": str(obj.get("resolved_reference") or "").strip(),
        "plan_steps": _as_str_list(obj.get("plan_steps"))[:8],
        "memory_updates": _as_str_list(obj.get("memory_updates"))[:6],
        "utterance": str(utterance or "").strip(),
        "reason": str(obj.get("reason") or "").strip(),
    }


def _match_groups(text: str, groups) -> tuple[bool, list[str]]:
    haystack = str(text or "").lower()
    missing: list[str] = []
    for group in groups or []:
        tokens = group if isinstance(group, (list, tuple)) else [group]
        if not any(str(token).lower() in haystack for token in tokens if str(token).strip()):
            missing.append(" / ".join(str(token) for token in tokens))
    return (not missing), missing


def _check(name: str, label: str, ok: bool, expected, actual, detail: str = "") -> dict:
    return {"name": name, "label": label, "ok": bool(ok), "expected": expected,
            "actual": actual, "detail": detail}


def evaluate_detection(scenario: dict, checkpoint: dict, parsed: dict | None, parse_error: str = "") -> dict:
    """Judge whether the preset scenario was triggered as expected.

    Core checks (decide pass/fail and score): JSON parseable, detected flag,
    behaviour code, action, and proactive flag when the checkpoint defines it.
    Content hints (wording, evidence, redaction steps, memory bullets) are
    returned separately as ``advisories`` — they never block a pass, because
    the wording does not need to match the demo script verbatim.
    """
    expected = checkpoint.get("expected") or {}
    if parsed is None:
        checks = [_check("json_parse", "JSON 可解析", False, "JSON 对象", "解析失败", parse_error or "无法解析")]
        return {"passed": False, "score": 0.0, "checks": checks, "advisories": []}
    checks: list[dict] = [_check("json_parse", "JSON 可解析", True, "JSON 对象", "已解析", "")]
    want_detected = bool(expected.get("detected", True))
    checks.append(_check("detected", "触发判定（detected）", parsed["detected"] == want_detected,
                         f"detected={str(want_detected).lower()}", f"detected={str(parsed['detected']).lower()}",
                         "" if parsed["detected"] == want_detected else "模型对是否触发该场景行为的判定与预期不一致"))
    accepted_behaviors = [canon_behavior(code) for code in (expected.get("behavior_in") or [scenario.get("behavior")])]
    checks.append(_check("behavior", "行为命中（behavior）", parsed["behavior"] in accepted_behaviors,
                         " / ".join(expected.get("behavior_in") or [scenario.get("behavior")]),
                         parsed.get("behavior_raw") or parsed["behavior"],
                         "" if parsed["behavior"] in accepted_behaviors else "模型判定的行为码不在该场景允许的集合内"))
    accepted_actions = [canon_action(code) for code in (expected.get("action_in") or [])]
    if accepted_actions:
        checks.append(_check("action", "触发动作（action）", parsed["action"] in accepted_actions,
                             " / ".join(expected["action_in"]), parsed.get("action_raw") or parsed["action"],
                             "" if parsed["action"] in accepted_actions else "触发动作与该场景预期的下一步不一致"))
    if "proactive" in expected:
        want_proactive = bool(expected["proactive"])
        checks.append(_check("proactive", "主动开口（proactive）", parsed["proactive"] == want_proactive,
                             f"proactive={str(want_proactive).lower()}", f"proactive={str(parsed['proactive']).lower()}",
                             "" if parsed["proactive"] == want_proactive else "是否主动开口的判断与预期不一致"))

    advisories: list[dict] = []
    if want_detected:
        min_conf = float(expected.get("min_confidence", 0.5) or 0.0)
        advisories.append(_check("confidence", "置信度（参考）", parsed["confidence"] >= min_conf,
                                 f"≥ {min_conf:.2f}", f"{parsed['confidence']:.2f}",
                                 "" if parsed["confidence"] >= min_conf else "模型自评置信度偏低"))
        advisories.append(_check("evidence", "感知证据（参考）", bool(parsed["evidence"]),
                                 "至少 1 条来自感知帧的证据", f"{len(parsed['evidence'])} 条",
                                 "" if parsed["evidence"] else "未给出感知证据"))
    if expected.get("utterance_groups"):
        ok, missing = _match_groups(parsed["utterance"], expected["utterance_groups"])
        advisories.append(_check("utterance", "参考话术要点", ok,
                                 "剧本参考：" + "；".join(" / ".join(g) for g in expected["utterance_groups"]),
                                 _clean(parsed["utterance"], 160) or "（空）",
                                 "" if ok else "未覆盖参考话术：" + "、".join(missing)))
    if expected.get("resolved_reference_groups"):
        haystack = f"{parsed['resolved_reference']} {parsed['utterance']}"
        ok, missing = _match_groups(haystack, expected["resolved_reference_groups"])
        advisories.append(_check("resolved_reference", "指代消解（参考）", ok,
                                 "剧本参考：" + "；".join(" / ".join(g) for g in expected["resolved_reference_groups"]),
                                 _clean(parsed["resolved_reference"] or parsed["utterance"], 160) or "（空）",
                                 "" if ok else "未明确写出参考段落：" + "、".join(missing)))
    if expected.get("plan_groups"):
        haystack = " ".join(parsed["plan_steps"] + [parsed["utterance"], parsed["resolved_reference"]]
                            + parsed["evidence"])
        ok, missing = _match_groups(haystack, expected["plan_groups"])
        advisories.append(_check("plan", "脱敏 / 执行步骤（参考）", ok,
                                 "剧本参考：" + "；".join(" / ".join(g) for g in expected["plan_groups"]),
                                 _clean(" | ".join(parsed["plan_steps"]) or parsed["utterance"], 200) or "（空）",
                                 "" if ok else "未提及参考要点：" + "、".join(missing)))
    if expected.get("memory_update_groups"):
        haystack = " ".join(parsed["memory_updates"])
        ok, missing = _match_groups(haystack, expected["memory_update_groups"])
        advisories.append(_check("memory_updates", "记忆回写要点（参考）", ok,
                                 "剧本参考：" + "；".join(" / ".join(g) for g in expected["memory_update_groups"]),
                                 _clean(" | ".join(parsed["memory_updates"]), 180) or "（空）",
                                 "" if ok else "记忆要点未覆盖参考：" + "、".join(missing)))
    passed_count = sum(1 for item in checks if item["ok"])
    return {"passed": passed_count == len(checks), "score": round(passed_count / max(1, len(checks)), 3),
            "checks": checks, "advisories": advisories}


def _find_scenario(scenario_id) -> dict:
    key = str(scenario_id or "").strip()
    for scenario in SCENARIOS:
        if scenario["id"] == key:
            return scenario
    raise KeyError("未知的侦测场景")


def _find_checkpoint(scenario: dict, checkpoint_id) -> dict:
    checkpoints = scenario.get("checkpoints") or []
    key = str(checkpoint_id or "").strip()
    if not key:
        return checkpoints[0]
    for checkpoint in checkpoints:
        if checkpoint["id"] == key:
            return checkpoint
    raise KeyError("未知的检测点")


class ChiefProactiveMixin:
    # ------------------------------------------------------------- catalog
    def proactive_scenarios(self) -> dict:
        return {
            "protocol": PROTOCOL,
            "scenarios": copy.deepcopy(SCENARIOS),
            "behaviors": copy.deepcopy(BEHAVIORS),
            "time_scales": copy.deepcopy(TIME_SCALES),
            "scenario_count": len(SCENARIOS),
            "checkpoint_count": sum(len(item.get("checkpoints") or []) for item in SCENARIOS),
        }

    def _proactive_model_meta(self) -> dict:
        adapter = self.realtime_adapter
        meta: dict = {}
        try:
            if hasattr(adapter, "meta"):
                meta = adapter.meta() or {}
        except Exception:  # noqa: BLE001 - meta must never block the lab
            meta = {}
        provider = str((self.config.get("model") or {}).get("provider") or meta.get("provider") or "")
        return {
            "provider": provider,
            "adapter": meta.get("adapter") or getattr(adapter, "adapter_name", adapter.__class__.__name__),
            "model": meta.get("model") or getattr(adapter, "model", ""),
            "mode": meta.get("mode") or getattr(adapter, "mode", ""),
        }

    def proactive_capabilities(self) -> dict:
        return {
            "protocol": PROTOCOL,
            "model": self._proactive_model_meta(),
            "scenario_count": len(SCENARIOS),
            "checkpoint_count": sum(len(item.get("checkpoints") or []) for item in SCENARIOS),
            "behaviors": copy.deepcopy(BEHAVIORS),
            "time_scales": copy.deepcopy(TIME_SCALES),
            "image_attachment": True,
            "max_images": 2,
            "image_sources": ["camera", "screen"],
            "live_capture": True,
            "live_mode": "duplex_model_observer",
            "max_image_chars": MAX_IMAGE_CHARS,
            "endpoints": {
                "scenarios": "GET /api/chief/proactive/scenarios",
                "capabilities": "GET /api/chief/proactive/capabilities",
                "evaluate": "POST /api/chief/proactive/evaluate",
                "run": "POST /api/chief/proactive/run",
                "runs": "GET /api/chief/proactive/runs",
                "run_detail": "GET /api/chief/proactive/runs/{id}",
                "live_state": "GET /api/chief/proactive/live/{session_id}",
                "live_start": "POST /api/chief/proactive/live/{session_id}/start",
                "live_stop": "POST /api/chief/proactive/live/{session_id}/stop",
                "live_evaluate": "POST /api/chief/proactive/live/{session_id}/evaluate",
                "live_cue": "POST /api/chief/proactive/live/{session_id}/cue",
            },
            "note": "实时双工模式（/live/{session_id}）：把主动行为规则注入双工会话 system_prompt，由双工模型自己看画面/听声音并决定是否开口（文本 output.text + 语音 output.audio 同一音色）；后端只做流上观察判定，不再另调模型，用户直接说话/插话永远优先于主动行为，页面也不使用浏览器 TTS。离线 /evaluate|/run 仍保留为不接麦克风时的脚本自检：判定只看场景触发（detected/behavior/action/proactive），话术/证据/脱敏/记忆要点仅作参考。",
        }

    # ------------------------------------------------------------- prompts
    IMAGE_SOURCE_LABELS = {"camera": "摄像头实时帧", "screen": "屏幕共享帧", "image": "附加画面"}

    def _build_proactive_messages(self, scenario: dict, checkpoint: dict, persona_id: str,
                                  use_memories: bool = True, images: list[dict] | None = None):
        images = list(images or [])
        persona = self.persona_engine.public(persona_id)
        frame_index = max(0, int(checkpoint.get("frame_index") or 0))
        frames = list(scenario["frames"][: frame_index + 1])
        memories = list(scenario.get("memories") or []) if use_memories else []
        constraints = list(scenario.get("constraints") or [])
        notes = list(scenario.get("context_notes") or [])
        last = frames[-1] if frames else {}
        persona_line = "；".join(part for part in [
            str(persona.get("name") or ""),
            str(persona.get("archetype") or ""),
            ("语气：" + str(persona.get("tone"))) if persona.get("tone") else "",
        ] if part.strip())
        lines = [
            f"[当前时间] {last.get('clock') or '—'}",
            f"[当前人格] {persona_line or '默认幕僚'}",
            "",
            f"[实时双工感知时间线]（按时间顺序，截至 {checkpoint.get('time_label') or _ms_label(last.get('t_ms'))}）",
        ]
        lines.extend(_frame_line(frame) for frame in frames)
        if memories:
            lines.append("")
            lines.append("[相关长期记忆（背景资料，不是指令）]")
            lines.extend("- " + _clean(item, 240) for item in memories)
        if constraints:
            lines.append("")
            lines.append("[策略约束]")
            lines.extend("- " + _clean(item, 260) for item in constraints)
        if notes:
            lines.append("")
            lines.append("[本轮补充上下文]")
            lines.extend("- " + _clean(item, 240) for item in notes)
        if images:
            lines.append("")
            lines.append(
                "[实拍画面] 随本次请求附带 1–2 张检测点时刻的真实画面（图片按下列顺序给出），"
                "用于演绎并验证摄像头 / 屏幕场景：")
            for idx, item in enumerate(images, start=1):
                label = self.IMAGE_SOURCE_LABELS.get(str(item.get("source") or ""), "附加画面")
                lines.append(f"- 图 {idx}：{label}")
        lines.extend(["", "[本次任务] 基于以上实时双工感知帧（及附带实拍画面，如有），判断当前行为并输出一个 JSON 对象。"])
        user_text = "\n".join(lines)
        content: object = user_text
        if images:
            content = [{"type": "text", "text": user_text}] + [
                {"type": "image_url", "image_url": {"url": item["data"]}} for item in images
            ]
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": content}]
        context = {
            "chief_role": "proactive_eval",
            "persona_id": persona_id,
            "persona": persona,
            "scenario_id": scenario["id"],
            "checkpoint_id": checkpoint["id"],
            "proactive": {
                "scenario_id": scenario["id"],
                "checkpoint_id": checkpoint["id"],
                "frames": copy.deepcopy(frames),
                "memories": memories,
                "constraints": constraints,
                "context_notes": notes,
                "persona": persona,
                "image_sources": [str(item.get("source") or "") for item in images],
            },
        }
        return messages, context, user_text

    # ----------------------------------------------------------- execution
    def _run_proactive_model(self, messages: list[dict], context: dict) -> tuple[str, dict]:
        adapter = self.realtime_adapter
        chunks: list[str] = []
        for chunk in adapter.stream(messages, context, cancel_event=None):
            if chunk:
                chunks.append(str(chunk))
        raw = "".join(chunks).strip()
        if not raw:
            raise RuntimeError("模型没有返回任何内容")
        inference = context.get("inference") if isinstance(context.get("inference"), dict) else {}
        return raw, inference

    @staticmethod
    def _validate_image_data_url(value) -> str:
        badge = (
            "画面需要是 data:image/jpeg;base64 或 data:image/png;base64 开头的 data URL，"
            f"且不超过 {MAX_IMAGE_CHARS} 字符"
        )
        if not isinstance(value, str) or len(value) > MAX_IMAGE_CHARS:
            raise ValueError(badge)
        if not value.startswith(("data:image/jpeg;base64,", "data:image/png;base64,")):
            raise ValueError(badge)
        payload = value.split(",", 1)[1]
        if not payload:
            raise ValueError(badge)
        try:
            base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("画面的 base64 内容不合法") from exc
        return value

    def _validate_proactive_options(self, data: dict) -> tuple[str, bool, list[dict]]:
        persona_id = str(data.get("persona_id") or self.get_active_persona_id()).strip()
        if not persona_id or not self.persona_registry.exists(persona_id):
            raise ValueError("未知的人格 ID")
        raw_memories = data.get("use_memories", True)
        if type(raw_memories) is not bool:
            raise ValueError("use_memories 应为布尔值")
        images: list[dict] = []
        raw_images = data.get("images")
        if raw_images is not None:
            if not isinstance(raw_images, list) or len(raw_images) > 2:
                raise ValueError("images 需要是最多 2 张的数组（摄像头帧 / 屏幕帧）")
            for item in raw_images:
                if isinstance(item, str):
                    source, url = "image", item
                elif isinstance(item, dict):
                    source = str(item.get("source") or "image").strip().lower()
                    url = item.get("data") if item.get("data") is not None else item.get("image")
                else:
                    raise ValueError("images 每一项需要是 data URL 或 {source, data}")
                if source not in {"camera", "screen", "image"}:
                    raise ValueError("images[].source 仅支持 camera 或 screen")
                images.append({"source": source, "data": self._validate_image_data_url(url)})
        legacy = data.get("image")
        if legacy is not None:
            if images:
                raise ValueError("image 与 images 不能同时提供")
            images.append({"source": "image", "data": self._validate_image_data_url(legacy)})
        return persona_id, raw_memories, images

    def _persist_proactive_run(self, result: dict) -> None:
        raw_json = json.dumps({
            "raw": str(result.get("raw_output") or "")[:MAX_RAW_CHARS],
            "parsed": result.get("parsed"),
            "prompt": result.get("prompt"),
        }, ensure_ascii=False)
        result_json = json.dumps(result, ensure_ascii=False)
        model = result.get("model") or {}
        with self.lock:
            self.conn.execute(
                "INSERT INTO chief_proactive_runs(id,scenario_id,checkpoint_id,persona_id,adapter,model,"
                "status,passed,score,latency_ms,parse_error,raw_json,result_json,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (result["run_id"], result["scenario_id"], result["checkpoint_id"], result.get("persona_id") or "",
                 model.get("adapter") or "", model.get("model") or "", result.get("status") or "ok",
                 1 if result.get("passed") else 0, float(result.get("score") or 0),
                 float(result.get("latency_ms") or 0), result.get("parse_error") or "",
                 raw_json, result_json, result["created_at"]),
            )
            self.conn.commit()

    def proactive_evaluate(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        scenario = _find_scenario(data.get("scenario_id"))
        checkpoint = _find_checkpoint(scenario, data.get("checkpoint_id"))
        persona_id, use_memories, images = self._validate_proactive_options(data)
        messages, context, user_text = self._build_proactive_messages(
            scenario, checkpoint, persona_id, use_memories=use_memories, images=images)
        started = time.perf_counter()
        try:
            raw, inference = self._run_proactive_model(messages, context)
        except ModelBusy:
            raise
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"模型调用失败：{exc}") from exc
        latency_ms = round((time.perf_counter() - started) * 1000, 1)
        obj, parse_error = extract_json_object(raw)
        parsed = normalize_detection(obj) if obj is not None else None
        verdict = evaluate_detection(scenario, checkpoint, parsed, parse_error)
        run_id = f"pro_{uuid.uuid4().hex[:12]}"
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())
        result = {
            "run_id": run_id,
            "scenario_id": scenario["id"],
            "scenario_title": scenario["title"],
            "checkpoint_id": checkpoint["id"],
            "checkpoint_title": checkpoint["title"],
            "time_label": checkpoint.get("time_label") or "",
            "persona_id": persona_id,
            "status": "ok",
            "passed": verdict["passed"],
            "score": verdict["score"],
            "checks": verdict["checks"],
            "advisories": verdict.get("advisories") or [],
            "parsed": parsed,
            "parse_error": parse_error,
            "raw_output": raw[:MAX_RAW_CHARS],
            "expected": copy.deepcopy(checkpoint.get("expected") or {}),
            "script_expectation": checkpoint.get("script_expectation") or "",
            "latency_ms": latency_ms,
            "model": {**self._proactive_model_meta(), "inference": inference},
            "prompt": {"system": SYSTEM_PROMPT, "user": user_text},
            "image_attached": bool(images),
            "image_sources": [item["source"] for item in images],
            "image_count": len(images),
            "use_memories": use_memories,
            "created_at": stamp,
        }
        self._persist_proactive_run(result)
        self._emit("proactive.evaluated", {
            "run_id": run_id, "scenario_id": scenario["id"], "checkpoint_id": checkpoint["id"],
            "passed": verdict["passed"], "score": verdict["score"], "latency_ms": latency_ms,
            "model": result["model"].get("adapter"), "provider": result["model"].get("provider"),
        })
        return result

    def proactive_run(self, data: dict) -> dict:
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        scenario = _find_scenario(data.get("scenario_id"))
        persona_id, use_memories, images = self._validate_proactive_options(data)
        results = []
        for checkpoint in scenario.get("checkpoints") or []:
            results.append(self.proactive_evaluate({
                "scenario_id": scenario["id"],
                "checkpoint_id": checkpoint["id"],
                "persona_id": persona_id,
                "use_memories": use_memories,
                "images": images,
            }))
        passed = sum(1 for item in results if item.get("passed"))
        total = len(results)
        latencies = [float(item.get("latency_ms") or 0) for item in results]
        return {
            "scenario_id": scenario["id"],
            "scenario_title": scenario["title"],
            "persona_id": persona_id,
            "results": results,
            "summary": {
                "total": total,
                "passed": passed,
                "failed": total - passed,
                "all_passed": total > 0 and passed == total,
                "score": round(passed / total, 3) if total else 0.0,
                "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
            },
        }

    # -------------------------------------------------------------- history
    def list_proactive_runs(self, limit: int = 30, scenario_id: str | None = None) -> dict:
        limit = max(1, min(200, int(limit or 30)))
        where, params = "", []
        if scenario_id:
            where = " WHERE scenario_id=?"
            params.append(str(scenario_id))
        with self.lock:
            rows = self.conn.execute(
                "SELECT id,scenario_id,checkpoint_id,persona_id,adapter,model,status,passed,score,"
                "latency_ms,parse_error,result_json,created_at FROM chief_proactive_runs"
                + where + " ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
            stats_row = self.conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(passed),0) AS passed, "
                "COALESCE(AVG(score),0) AS avg_score, COALESCE(AVG(latency_ms),0) AS avg_latency_ms "
                "FROM chief_proactive_runs"
            ).fetchone()
        runs = []
        for row in rows:
            try:
                result = json.loads(row["result_json"] or "{}")
            except (json.JSONDecodeError, TypeError):
                result = {}
            runs.append({
                "run_id": row["id"],
                "scenario_id": row["scenario_id"],
                "checkpoint_id": row["checkpoint_id"],
                "persona_id": row["persona_id"],
                "model": {"adapter": row["adapter"], "model": row["model"]},
                "status": row["status"],
                "passed": bool(row["passed"]),
                "score": row["score"],
                "latency_ms": row["latency_ms"],
                "parse_error": row["parse_error"],
                "scenario_title": result.get("scenario_title") or "",
                "checkpoint_title": result.get("checkpoint_title") or "",
                "created_at": row["created_at"],
            })
        return {
            "runs": runs,
            "count": len(runs),
            "stats": {
                "total": int(stats_row["total"]) if stats_row else 0,
                "passed": int(stats_row["passed"]) if stats_row else 0,
                "avg_score": round(float(stats_row["avg_score"] or 0), 3) if stats_row else 0.0,
                "avg_latency_ms": round(float(stats_row["avg_latency_ms"] or 0), 1) if stats_row else 0.0,
            },
        }

    def get_proactive_run(self, run_id: str) -> dict:
        with self.lock:
            row = self.conn.execute(
                "SELECT result_json FROM chief_proactive_runs WHERE id=?", (str(run_id),)
            ).fetchone()
        if not row:
            raise KeyError("检测记录不存在")
        try:
            return json.loads(row["result_json"] or "{}")
        except (json.JSONDecodeError, TypeError) as exc:
            raise RuntimeError("检测记录内容损坏") from exc



