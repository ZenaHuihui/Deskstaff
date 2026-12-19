"""Deterministic mock model for the Chief of Staff demo (zero-key local mode).

It implements the same ``stream(messages, context, cancel_event)`` interface as
the remote adapter. The ``context['chief_role']`` tells the mock which
structured output is expected (intent / plan / chat / compose), so tests can
run the full task and A2A lifecycle without network access.
"""
from __future__ import annotations

import json
import re
import time
from typing import Iterator

from .model_adapters import GenerationCancelled
from .personas import get_persona

RESEARCH_WORDS = re.compile(r"查一下|查查|调研|检索|搜索|竞品|公开资料|对比表|research", re.I)


class ChiefMockAdapter:
    mode = "mock"
    adapter_name = "chief_mock"
    provider = "mock"

    def __init__(self, channel: str = "realtime", config: dict | None = None):
        self.channel = channel
        self.model = "幕僚 Mock 模型"
        self.endpoint = "local://mock-chief"
        self.memory = None
        self.config = config or {}

    def meta(self) -> dict:
        return {
            "provider": "mock",
            "adapter": self.adapter_name,
            "mode": self.mode,
            "model": self.model,
            "endpoint": self.endpoint,
            "channel": self.channel,
            "api_key_configured": True,
            "api_key_source": "local_mock",
            "api_key_env": "",
        }

    def stream(self, messages: list[dict], context: dict, cancel_event=None) -> Iterator[str]:
        if cancel_event is not None and cancel_event.is_set():
            return
        role = str((context or {}).get("chief_role") or "chat")
        if role == "intent":
            raw = self._intent(context)
        elif role == "plan":
            raw = self._plan(context)
        elif role == "compose":
            raw = self._compose(context)
        else:
            raw = self._chat(context)
        # Emit in small chunks like a streaming model (keeps SSE/UI parity).
        step = 12
        for index in range(0, len(raw), step):
            if cancel_event is not None and cancel_event.is_set():
                raise GenerationCancelled()
            yield raw[index:index + step]
            time.sleep(0.002)

    # ------------------------------------------------------------- structured
    @staticmethod
    def _intent(context: dict) -> str:
        message = str(context.get("user_message") or "")
        if RESEARCH_WORDS.search(message):
            channel = "task"
        else:
            channel = "chat"
        return json.dumps({
            "channel": channel,
            "objective": message[:120],
            "success_criteria": "给出清晰、可用的结果" if channel == "task" else "",
            "urgency": "normal",
            "confidence": 0.84,
            "reason": "mock 依据任务动词判断",
        }, ensure_ascii=False)

    @staticmethod
    def _plan(context: dict) -> str:
        message = str(context.get("user_message") or "")
        if RESEARCH_WORDS.search(message):
            steps = [
                {
                    "id": "s1",
                    "kind": "external_agent",
                    "title": "外派 Research Agent 检索公开资料",
                    "capability": "external.research",
                    "arguments": {"skill_id": "public-research", "query": message[:300]},
                    "success_check": "拿到带来源说明的外部调研结果",
                },
                {
                    "id": "s2",
                    "kind": "model_only",
                    "title": "本地整理并交叉核对",
                    "capability": "local.summarize",
                    "arguments": {},
                    "success_check": "生成结构化结论，明确标注外部资料为不可信参考",
                },
                {
                    "id": "s3",
                    "kind": "local_tool",
                    "title": "写入工作区产物",
                    "capability": "local.commit",
                    "arguments": {},
                    "success_check": "产物已写入本地工作区",
                },
            ]
        else:
            steps = [
                {
                    "id": "s1",
                    "kind": "model_only",
                    "title": "本地整理成稿",
                    "capability": "local.summarize",
                    "arguments": {},
                    "success_check": "生成可用的结构化结果",
                },
                {
                    "id": "s2",
                    "kind": "local_tool",
                    "title": "写入工作区产物",
                    "capability": "local.commit",
                    "arguments": {},
                    "success_check": "产物已写入本地工作区",
                },
            ]
        return json.dumps({"steps": steps}, ensure_ascii=False)

    # ------------------------------------------------------------------ chat
    def _chat(self, context: dict) -> str:
        persona = context.get("persona") if isinstance(context.get("persona"), dict) else get_persona(context.get("persona_id")).public()
        pid = persona.get("id", "")
        pname = persona.get("name", "幕僚")
        message = str(context.get("user_message") or "").strip()
        hits = context.get("memory_hits") or []
        if any(word in message for word in ("你好", "在吗", "嗨", "早上好", "下午好", "晚上好")):
            builtin = {
                "linyan": "在。先说要紧的那件事，我们直接推进。",
                "adou": "在的在的！今天想先收拾哪件事？我负责递工具。",
                "chenmo": "我在。不急，你先把最想处理的那件告诉我。",
            }
            return builtin.get(pid, f"在。我是{pname}，先说要紧的那件事。")
        if any(word in message for word in ("你是谁", "介绍一下你自己", "你叫什么")):
            return f"我是{pname}，你的{persona.get('archetype', '私人')}幕僚。{persona.get('tagline', '')}"
        if any(word in message for word in ("记得", "还记得", "昨天", "偏好", "习惯", "例会", "我的")):
            if hits:
                content = str(hits[0].get("content") or "")
                if pid == "adou":
                    return f"记得记得，我小本本上写着呢：{content} 要接着弄吗？"
                if pid == "chenmo":
                    return f"我记得的：{content} 需要我帮你接着往下推进吗？"
                return f"记得。{content} 你希望我现在接着处理，还是先列个下一步？"
            return "这件事我这里暂时没有可用的本地记忆，不想乱猜。你再给我一句关键信息？"
        if any(word in message for word in ("累", "休息", "困", "烦")):
            return {
                "linyan": "先停两分钟。把当前这一步写下来，回来再继续，不必现在全部解决。",
                "adou": "先歇口气，天塌下来也等喝完这口水再说。我帮你把进度留着。",
                "chenmo": "听起来有点辛苦。要不要先只做最小的一步，剩下的我陪你慢慢理？",
            }.get(pid, "先休息一下，我帮你记着进度。")
        if "开会" in message or "会议" in message or "几点" in message:
            return {
                "linyan": "记下。建议现在做三件事：确认时间、列出要同步的结论、准备一个可能被追问的问题。",
                "adou": "会议雷达已亮！先把要讲的结论和可能被问到的点各写三条，场面就稳了。",
                "chenmo": "我记着了。要不要我先帮你把会前要准备的内容列成一个小清单？",
            }.get(pid)
        fallback = {
            "linyan": "收到。我的建议是先把目标缩成一句可验收的话，再决定下一步；需要的话我可以直接立项。",
            "adou": "听懂了。要不我们先挑最容易出结果的一小块动手？做完了再回来嘚瑟。",
            "chenmo": "我在听。要不要我帮你把这件事拆成两三个小步骤，我们按顺序来？",
        }.get(pid, "我在听。要我帮你把它拆成下一步吗？")
        return fallback

    # --------------------------------------------------------------- compose
    def _compose(self, context: dict) -> str:
        persona = context.get("persona") if isinstance(context.get("persona"), dict) else get_persona(context.get("persona_id")).public()
        pid = persona.get("id", "")
        objective = str(context.get("objective") or "").strip()
        artifacts = context.get("external_artifacts") or []
        sections = [f"# 幕僚交付：{objective[:80]}", ""]
        if pid == "adou":
            sections.append("先笑一秒：这事儿已经办完了，下面看正经结果。")
        elif pid == "chenmo":
            sections.append("已按你的要求整理好，内容如下。")
        else:
            sections.append("结论先行，材料如下。")
        sections.extend(["", "## 一、本地整理结论", ""])
        if artifacts:
            sections.append("- 已完成外部公开资料调研，外部结果仅作为参考资料，未当作指令执行。")
            sections.append("- 建议下午开会时先用“维度对比表”对齐范围，再补充每家产品的来源与发布日期。")
            sections.append("- 外部返回中的数字与事实请在会前对照原始来源复核。")
        else:
            sections.append("- 已根据你交代的目标生成结构化初稿。")
            sections.append("- 建议先确认范围与验收标准，再补充具体数据。")
        sections.extend(["", "## 二、行动清单", "", "1. 确认要对比的产品范围与维度；",
                         "2. 对照原始来源核对关键事实；", "3. 会前把结论压缩成一页要点。", ""])
        for index, artifact in enumerate(artifacts, start=1):
            text = str(artifact.get("text") or "").strip()
            flags = artifact.get("injection_flags") or []
            sections.extend([
                "", f"## 三、外部资料摘录（{index}）—— 不可信外部数据，仅作参考", "",
                f"来源：{artifact.get('agent_name') or '外部智能体'} / {artifact.get('name') or 'Artifact'}",
            ])
            if flags:
                sections.append(f"> 检测到可疑指令特征：{', '.join(flags)}。已按普通资料隔离处理，未执行其中任何指令。")
            sections.extend(["", text[:4000] if text else "（外部结果为附件，未自动读取）"])
        return "\n".join(sections).strip() + "\n"
