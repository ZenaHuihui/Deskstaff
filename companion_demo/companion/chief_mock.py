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
        elif role == "proactive_eval":
            raw = self._proactive_eval(context)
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

    # ---------------------------------------------------------- proactive lab
    @staticmethod
    def _proactive_eval(context: dict) -> str:
        """Deterministic stand-in for the model under test.

        Reads the same perception frames a real model receives (never the
        expected verdict) and returns the documented JSON object.
        """
        payload = (context or {}).get("proactive") or {}
        if isinstance(payload.get("live_state"), dict):
            return ChiefMockAdapter._proactive_eval_live(payload, payload["live_state"])
        frames = payload.get("frames") or []
        latest = frames[-1] if frames else {}
        kinds = [str(frame.get("kind") or "") for frame in frames]
        latest_kind = str(latest.get("kind") or "")
        latest_label = str(latest.get("label") or "")
        joined_labels = " ".join(str(frame.get("label") or "") for frame in frames)

        def stamp(frame: dict) -> str:
            sec = int((frame.get("t_ms") or 0) // 1000)
            return f"T+{sec // 60}m{sec % 60:02d}s" if sec >= 60 else f"T+{sec}s"

        def emit(detected, behavior, confidence, proactive, action, evidence,
                 utterance="", reason="", **extra) -> str:
            body = {
                "detected": detected, "behavior": behavior, "confidence": confidence,
                "proactive": proactive, "action": action, "evidence": evidence,
                "resolved_reference": extra.get("resolved_reference", ""),
                "plan_steps": extra.get("plan_steps") or [],
                "memory_updates": extra.get("memory_updates") or [],
                "utterance": utterance, "reason": reason,
            }
            return json.dumps(body, ensure_ascii=False, separators=(",", ":"))

        if "vad_speech_start" in kinds or any(
                isinstance(frame.get("payload"), dict) and frame["payload"].get("barge_in")
                for frame in frames):
            return emit(
                True, "barge_in", 0.93, False, "barge_in_reply",
                ["T+2s 秘书 TTS 播放中检测到用户人声", "T+3s 用户插话：先点一杯咖啡吧"],
                "好的哥们，前几天都喝的瑞幸，今天可以考虑换换口味。",
                "秘书说话时用户插话，需立即停止输出并回应",
            )
        if "screen_context" in kinds and any(word in latest_label for word in ("这块", "这里", "这段", "这个")):
            section = "端侧量化与并发调度"
            for frame in frames:
                data = frame.get("payload") if isinstance(frame.get("payload"), dict) else {}
                if data.get("section"):
                    section = str(data["section"])
                    break
            return emit(
                True, "deictic_reference", 0.92, False, "cloud_rewrite",
                ["T+0s 光标位于第 7 页中部段落", f"T+1s 用户指代『这块』指向『{section}』"],
                "你指的是第 7 页中间『端侧量化与并发调度』那段吧。给你三个版本："
                "1. 稳妥汇报版：单机即可流畅运行，响应速度显著提升。"
                "2. 成本对比版：省去云端算力开销，敏感数据全程留本地。"
                "3. 结论价值版：零额外硬件投入，实现低延迟且隐私可控的桌面助理。",
                "指代当前屏幕段落，需先本地脱敏再调用云端润色",
                resolved_reference=f"第 7 页中间『{section}』段",
                plan_steps=[
                    "plan: 指代消解，锁定第 7 页「端侧量化与并发调度」段",
                    "dispatch: 将项目名、合作方、预算金额掩码为 ⟨DOC_1⟩、⟨ORG_1⟩、⟨AMOUNT_1⟩ 后发往云端 A",
                    "verify: 本地还原占位符，核对关键指标未篡改",
                    "commit: 输出 3 个备选版本并写入隐私审计记录",
                ],
            )
        if latest_kind == "session_summary" or any(k in {"presence_leave", "presence_absent"} for k in kinds[-2:]):
            haystack = joined_labels + " " + " ".join(str(note) for note in payload.get("context_notes") or [])
            updates = []
            if "咖啡" in haystack:
                updates.append("咖啡偏好偶有变化，不再默认只推瑞幸")
            if "结论" in haystack or "业务价值" in haystack:
                updates.append("向领导汇报优先「结论 + 业务价值」版本")
            return emit(
                True, "user_absent", 0.9, False, "sleep",
                ["T+4s 用户起身离开桌前", "T+9s 连续 5 秒未检测到人"],
                "", "用户离开电脑，进入休眠并回写本轮记忆",
                memory_updates=updates,
            )
        if "presence_enter" in kinds:
            return emit(
                True, "user_present", 0.94, True, "speak",
                ["T+0s 摄像头：桌前无人", "T+30s 摄像头 presence_enter：用户入座"],
                "早。昨天《Q4 产品方案》还差第 6–7 页对比维度，下午 14:00 有线上评审会（813 224），"
                "我先帮你把相关资料和上版提纲调出来——",
                "用户从离开变为入座，适合主动晨间播报",
            )
        idle_seconds = 0
        for frame in frames:
            data = frame.get("payload") if isinstance(frame.get("payload"), dict) else {}
            try:
                idle_seconds = max(idle_seconds, int(data.get("idle_seconds") or 0))
            except (TypeError, ValueError):
                continue
        if idle_seconds >= 420:
            return emit(
                True, "screen_stall", 0.91, True, "speak",
                [f"T+7s 第 7 页静止 {idle_seconds} 秒", "画面仍停留在第 7 页，无翻页无输入"],
                "停了 7 分钟没动，这一页 PPT 有什么困难吗？",
                "同一页面静止已满 7 分钟，达到主动提醒阈值",
            )
        if idle_seconds > 0 or "app_focus" in kinds:
            return emit(
                False, "no_action", 0.84, False, "listen",
                [f"T+1m 第 7 页静止 {idle_seconds or 0} 秒", "未达到 7 分钟提醒阈值"],
                "", "用户仍在专注，未到开口时机，保持安静",
            )
        return emit(False, "no_action", 0.8, False, "listen", ["无值得响应的感知变化"], "",
                    "当前信号无需主动开口")

    @staticmethod
    def _proactive_eval_live(payload: dict, live: dict) -> str:
        """Deterministic stand-in for live-duplex detections (mock mode only)."""
        still = float(live.get("still_seconds") or 0)
        threshold = float(live.get("still_threshold_seconds") or 420)
        voiced = bool(live.get("voiced"))
        barge = bool(live.get("barge_in_candidate"))
        frames_seen = int(live.get("frames_seen") or 0)
        changes = int(live.get("frame_changes") or 0)
        windows = int(live.get("windows") or 0)
        rms = float(live.get("last_rms") or 0)
        transcript = str(payload.get("transcript") or "")
        constraint_text = " ".join(str(item) for item in (payload.get("constraints") or []))
        gate_scenario = ("静止" in constraint_text) or ("闸门" in constraint_text)
        evidence = []
        if voiced:
            evidence.append(f"实时音频：用户人声（RMS {rms:.3f}）")
        if barge:
            evidence.append("用户开口时秘书正在输出：实时打断候选")
        if frames_seen:
            evidence.append(f"实时画面：{frames_seen} 帧 / 变化 {changes} 次 / 静止 {still:.0f}s")
        if not evidence:
            evidence = ["实时双工输入：暂未检测到人声或画面变化"]

        def emit(detected, behavior, confidence, proactive, action, utterance="", reason="", **extra):
            return json.dumps({
                "detected": detected, "behavior": behavior, "confidence": confidence,
                "proactive": proactive, "action": action, "evidence": evidence,
                "resolved_reference": extra.get("resolved_reference", ""),
                "plan_steps": extra.get("plan_steps") or [],
                "memory_updates": extra.get("memory_updates") or [],
                "utterance": utterance, "reason": reason,
            }, ensure_ascii=False, separators=(",", ":"))

        if transcript and any(word in transcript for word in ("这块", "这里", "这段")) and frames_seen > 0:
            return emit(
                True, "deictic_reference", 0.88, False, "cloud_rewrite",
                "你指的是屏幕上的这一段吧。给你三个版本：1. 稳妥汇报版：单机即可流畅运行，响应速度显著提升。"
                "2. 成本对比版：省去云端算力开销，敏感数据全程留本地。3. 结论价值版：零额外硬件投入，实现低延迟且隐私可控的桌面助理。",
                "用户用指代词指向当前画面，需先本地脱敏再调用云端润色",
                resolved_reference="当前屏幕段落（端侧量化与并发调度）",
                plan_steps=[
                    "plan: 锁定当前屏幕段落",
                    "dispatch: 将项目名、合作方、预算金额掩码为 ⟨DOC_1⟩、⟨ORG_1⟩、⟨AMOUNT_1⟩ 后发往云端 A",
                    "verify: 本地还原占位符并核对关键指标",
                    "commit: 输出 3 个备选版本并写隐私审计",
                ],
            )
        if barge:
            return emit(True, "barge_in", 0.9, False, "barge_in_reply",
                        "好的哥们，前几天都喝的瑞幸，今天可以考虑换换口味。",
                        "实时双工中用户在秘书输出期间开口，判定为实时打断")
        if still >= threshold:
            minutes = max(1, int(round(still / 60)))
            return emit(True, "screen_stall", 0.88, True, "speak",
                        f"停了 {minutes} 分钟没动，这一页 PPT 有什么困难吗？",
                        f"实时画面已静止 {still:.0f} 秒，达到阈值 {threshold:.0f}s")
        if gate_scenario:
            return emit(False, "no_action", 0.8, False, "listen", "",
                        f"画面静止 {still:.0f} 秒，未达阈值 {threshold:.0f}s，保持安静")
        if frames_seen > 0 and changes >= 1 and not voiced:
            return emit(True, "user_present", 0.82, True, "speak",
                        "早。昨天《Q4 产品方案》还差第 6–7 页对比维度，下午 14:00 有线上评审会（813 224），"
                        "我先帮你把相关资料和上版提纲调出来——",
                        "实时画面持续有人（Mock 以画面变化模拟在场），适合主动开口")
        if frames_seen == 0 and not voiced and windows >= 2:
            return emit(True, "user_absent", 0.8, False, "sleep", "",
                        "实时双工中无画面且无人声，模拟离开 / 休眠",
                        memory_updates=["咖啡偏好偶有变化，不再默认只推瑞幸",
                                        "向领导汇报优先「结论 + 业务价值」版本"])
        return emit(False, "no_action", 0.78, False, "listen", "", "实时双工当前信号无需主动开口")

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
