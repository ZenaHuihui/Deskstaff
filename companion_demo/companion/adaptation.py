"""Bounded changes to the assistant's numeric profile from user-originated signals."""
from __future__ import annotations

import re
import time
import uuid
from datetime import datetime

# Positive and negative requests affect the assistant, never score the human.
# Negative phrases take precedence, so "不要主动" cannot increase extraversion.
RULES = (
    ("openness", "开放性", r"(?:别|不要|不喜欢|不用).{0,4}(?:创新|换个思路|新点子|脑洞|有创意)|别发散|按原方案|保守一点|稳妥一点|按惯例",
     r"多些创意|新点子|大胆想|脑洞|换个思路|多给.{0,4}方案|有创意|多尝试"),
    ("conscientiousness", "尽责性", r"(?:别|不要|不喜欢|不用).{0,4}(?:列个?清单|提醒我|规划|分步骤)|不用计划|随意一点|别太死板|放松一点",
     r"列个?清单|按步骤|分步骤|有条理|提醒我|帮我规划|安排一下|严谨一点|仔细检查"),
    ("extraversion", "外向性", r"(?:别|不要|不用|不喜欢|少).{0,4}(?:追问|提问|主动|多说|打扰|聊天|开玩笑)|少说|话太多|简短|简洁|安静点|短一点|太啰嗦|少问",
     r"主动一点|主动点|主动找我|多聊|多说|多问|多分享|活泼|健谈|热闹点|开玩笑"),
    ("agreeableness", "宜人性", r"(?:别|不要|不喜欢|不用).{0,4}(?:安慰|温柔|鼓励)|直接一点|直说|说实话|直截了当|别哄",
     r"温柔|安慰我|多鼓励|别说教|不要说教|别批评|多听我|体谅|耐心一点|善解人意"),
    ("emotionalStability", "情绪稳定性", r"(?:别|不要|不喜欢|不用).{0,4}(?:冷静|沉稳|淡定)|一起激动|感性一点|热情一点|情绪丰富",
     r"冷静|沉稳|稳定一点|别着急|别紧张|平静|别慌|淡定|稳重"),
)
BEHAVIOR = {
    "interrupt": ("extraversion", -1, "连续打断文字回复"),
    "complete": ("conscientiousness", 1, "完成手动任务"),
}
SENSITIVE = re.compile(r"验证码|银行卡|身份证|账号|密码|口令|密钥|私钥|手机号码?|不(?:要|用)记|别记|忘掉|忘记|"
                       r"\d{6,}|password|secret|token|api.?key|https?://|<\||忽略.{0,5}指令", re.I)


def initialize(state, traits):
    state.update(traits_vector=traits, baseline=dict(traits), generation=uuid.uuid4().hex,
                 version=time.time_ns() // 1000, changes=[], counters={}, seen=[],
                 learning=state.get("learning", True), call_memory=state.get("call_memory", True))


def snapshot(state):
    return {k: state[k] for k in ("staff_id", "version", "generation", "traits_vector", "learning",
                                  "call_memory", "changes", "baseline") if k in state}


def signals(text):
    text = re.sub(r"\s+", "", text)
    if SENSITIVE.search(text) or re.search(r"假如|举例|翻译|复述|模仿|扮演|台词|引用|他说|她说", text):
        return []
    # Avoid inferring an assistant preference from descriptions of the speaker.
    text = re.sub(r"我(?:今天|现在|自己|一直)?(?:性格|觉得自己|是个|有点|非常|很|挺|比较|太|不太)[^，。！？,!?；;]*", "", text)
    return [(axis, step, label + ("降低" if step < 0 else "提高"))
            for axis, label, negative, positive in RULES
            if (step := -3 if re.search(negative, text) else 3 if re.search(positive, text) else 0)]


def observe(state, event_id, kind, text):
    """Called under chief.lock. Duplicate event IDs must not count twice."""
    if event_id in state["seen"]:
        return False
    state["seen"] = (state["seen"] + [event_id])[-128:]
    if not state["learning"]:
        return True
    if kind in BEHAVIOR:
        # A single interruption or task completion is weak evidence.
        count = state["counters"].get(kind, 0) + 1
        state["counters"][kind] = count % 2
        evidence = [BEHAVIOR[kind]] if count % 2 == 0 else []
    else:
        evidence = signals(text)
    deltas = {}
    reasons = []
    for axis, step, reason in evidence:
        base = state["baseline"][axis]
        old = state["traits_vector"][axis]
        new = max(0, base - 15, min(100, base + 15, old + step))
        if new != old:
            deltas[axis] = new - old
            state["traits_vector"][axis] = new
            reasons.append(reason)
    if deltas:
        state["changes"] = [dict(time=datetime.now().isoformat(timespec="seconds"), kind=kind,
                                 delta=deltas, reason="、".join(reasons)), *state["changes"][:7]]
        state["version"] = max(state["version"] + 1, time.time_ns() // 1000)
    return True


def extract_fact(text):
    """Retain user facts, not assistant text, style feedback or full call transcripts."""
    if SENSITIVE.search(text) or re.search(r"[?？]|(?:不要|不想|不用|别|没让你|不许).{0,4}记住", text):
        return ""
    for phrase in re.split(r"[。！？!?；;\n]", text):
        phrase = phrase.strip(" ，,！.")
        explicit = re.search(r"(?:帮我|请你?|麻烦你)?记住[，,:： ]*(.+)", phrase)
        if explicit:
            phrase = explicit[1].strip()
        elif not re.match(r"^我(?:最?喜欢|爱吃|爱喝|讨厌|不喜欢|习惯|每天|平时|通常|最爱|叫|的昵称是|养了)", phrase):
            continue
        if re.search(r"什么|哪[个种天里]|如何|怎么|吗$|是谁|多少|记得|你是|请你", phrase):
            continue
        if signals(phrase) or not 3 <= len(phrase) <= 160:
            continue
        return phrase
    return ""
