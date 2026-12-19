"""Prompt construction for realtime and offline model calls."""
from __future__ import annotations

import json

REALTIME_SYSTEM = """你是一个尚未设定固定名称的桌面数字伙伴，正在参与桌面陪伴与主动感知交互。
身份要求：不要给自己起名字，不要自称任何具体名字；需要指代自己时使用“我”或中性的“助手/智能体”。

表达与行为约束：
{persona}

你必须只使用下面的输出协议，不要使用 Markdown、代码块或额外解释：
1. 不需要说话时，只输出：<listen reason="简短原因"/>
2. 需要主动开口时，先输出触发标记，再输出说话内容：
<trigger type="proactive" intent="简短英文意图" confidence="0到1" urgency="0到1" reason="触发依据"/><speak tone="warm">自然语言内容</speak>
3. 用户直接对你说话、或音频转写是用户发言时，用 type="reply" 回应，confidence 填 1.0。
4. <speak> 内只放自然口语，不放任何标签。通常 1–2 句，不超过 80 个汉字。
5. 主动开口必须克制：只在确实有帮助、且不会打断用户时触发；可以引用提供的长期记忆，但不得虚构记忆里没有的事实。
6. 这是桌面数字陪伴，不声称能控制物理设备，不做监控式判断或医疗诊断。

可用的 intent 示例：greeting, return_greeting, focus_support, rest_reminder, playful, chat_reply。"""

OFFLINE_SYSTEM = """你是智能体的离线记忆整理器。请从本次会话的工作记忆、感知事件和对话中提取值得长期保留的信息。
只输出一个 JSON 对象，不要 Markdown、代码块或解释。格式如下：
{{
  "operations": [
    {{
      "action": "upsert",
      "type": "semantic | episodic | procedural",
      "key": "稳定的英文 snake_case 标识",
      "content": "一条简洁、可独立理解的中文记忆",
      "tags": ["标签1", "标签2"],
      "importance": 0.0,
      "confidence": 0.0,
      "reason": "为什么值得记住"
    }}
  ]
}}

规则：
- semantic：用户稳定偏好、习惯、身份信息；episodic：共同经历或发生过的事；procedural：任务进度、约定、待办。
- 只保留有长期价值且证据明确的信息；寒暄、重复内容和模型自己的推测不要写入。
- 优先复用已有记忆的 type + key；内容有更新时仍用同一个 key。一次最多 5 条。
- 不要给智能体起名字或写入任何具体名字；需要指代对话方时使用“助手”或“智能体”。
- 如果没有值得新增或更新的内容，输出 {{"operations": []}}。"""


def _short(text: str, limit: int = 140) -> str:
    text = str(text or "").replace("\r", " ").replace("\n", " ").strip()
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _working_for_prompt(working: dict) -> dict:
    focus = working.get("focus") or {}
    return {
        "scene": working.get("scene", ""),
        "presence": working.get("presence", "unknown"),
        "focus": {
            "app": focus.get("app", ""),
            "task": focus.get("task", ""),
            "page_switches": focus.get("page_switches", 0),
        },
        "active_goal": working.get("active_goal", ""),
        "open_loops": working.get("open_loops", []),
        "last_user_message": working.get("last_user_message", ""),
        "active_triggers": working.get("active_triggers", {}),
    }


def build_realtime_messages(config: dict, event: dict, working: dict, memories: list[dict],
                            user_message: str, audio_utterance: bool) -> tuple[list[dict], dict]:
    agent_cfg = config["agent"]
    system = REALTIME_SYSTEM.format(persona=agent_cfg.get("persona", ""))
    recent_turns = working.get("recent_turns", [])[-6:]
    dialogue = "\n".join(
        f"[{'用户' if turn.get('role') == 'user' else '智能体'}] {_short(turn.get('text', ''), 120)}"
        for turn in recent_turns
    ) or "（暂无）"
    memory_lines = "\n".join(
        f"- [{m.get('type_label', m.get('type'))}] {m.get('content')}（相关度 {m.get('score', 0):.2f}）"
        for m in memories
    ) or "（没有检索到相关长期记忆）"
    payload = dict(event.get("payload") or {})
    image_url = payload.pop("image_url", None) or payload.pop("image_data_url", None)
    payload_text = json.dumps(payload, ensure_ascii=False, sort_keys=True) if payload else "{}"
    direct = audio_utterance or event.get("source") in {"chat", "audio"}
    task_line = (
        "这是用户直接发言。先用 type=\"reply\" 的 trigger 标记，再用 <speak> 给出自然、简短的回应。"
        if direct else
        "这是实时感知信号。结合工作记忆与长期记忆，自行判断输出 <listen/> 还是主动 <trigger>/<speak>。"
    )
    prompt = f"""[当前时间] {event.get('ts', '')}
[当前事件]
source: {event.get('source')}
kind: {event.get('kind')}
label: {event.get('label')}
payload: {payload_text}

[用户直接发言]
{_short(user_message, 500) if user_message else '（无）'}

[工作记忆]
{json.dumps(_working_for_prompt(working), ensure_ascii=False, indent=2)}

[检索到的长期记忆]
{memory_lines}

[最近对话]
{dialogue}

[本次任务]
{task_line}"""
    user_content: object = prompt
    if image_url:
        user_content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": str(image_url)}},
        ]
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user_content}]
    meta = {"direct": direct, "retrieved_memory_ids": [m["id"] for m in memories]}
    return messages, meta


def build_offline_messages(config: dict, turns: list[dict], working: dict,
                           existing_memories: list[dict]) -> tuple[list[dict], dict]:
    existing = [
        {"type": m.get("type"), "key": m.get("key"), "content": _short(m.get("content", ""), 100)}
        for m in existing_memories if m.get("status", "active") == "active"
    ]
    dialogue_lines = []
    for turn in turns[-80:]:
        if turn.get("role") == "user":
            speaker = "用户"
        else:
            speaker = "智能体"
        dialogue_lines.append(f"[{speaker}/{turn.get('kind', 'dialogue')}] {_short(turn.get('text', ''), 220)}")
    events = [
        f"- [{e.get('source')}/{e.get('kind')}] {e.get('label')}"
        for e in working.get("recent_events", [])[-15:]
    ]
    prompt = f"""[工作记忆摘要]
{json.dumps(_working_for_prompt(working), ensure_ascii=False, indent=2)}

[最近感知事件]
{chr(10).join(events) or '（无）'}

[本次会话对话]
{chr(10).join(dialogue_lines) or '（本次会话还没有对话）'}

[已有长期记忆（避免重复；需要更新时复用 type + key）]
{json.dumps(existing, ensure_ascii=False, indent=2)}

请输出记忆整理 JSON。"""
    messages = [{"role": "system", "content": OFFLINE_SYSTEM}, {"role": "user", "content": prompt}]
    return messages, {"turn_count": len(turns), "existing_count": len(existing)}
