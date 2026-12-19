"""Model adapters: local mock for the demo and OpenAI-compatible local server."""
from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from typing import Iterator

from .config import extraction_config
from .protocol import make_chunks


class GenerationCancelled(Exception):
    pass


def _trigger(type_: str, intent: str, confidence: float, urgency: float, reason: str) -> str:
    return (
        f'<trigger type="{type_}" intent="{intent}" confidence="{confidence:.2f}" '
        f'urgency="{urgency:.2f}" reason="{reason}"/>'
    )


def _speak(text: str, tone: str = "warm") -> str:
    return f'<speak tone="{tone}">{text}</speak>'


def _listen(reason: str) -> str:
    return f'<listen reason="{reason}"/>'


class MockModelAdapter:
    """Deterministic local simulator for CPM-o 4.5, used when no weights are running.

    It consumes the exact same prompts/context as a real adapter and streams the
    exact same protocol, so parser, policy, memory and UI code are unchanged
    when switching to a locally served model.
    """

    mode = "mock"
    adapter_name = "mock_local"

    def __init__(self, channel: str, agent_cfg: dict):
        self.channel = channel
        self.model = "CPM-o 4.5 Simulator"
        self.endpoint = "local://mock-cpm-o-4.5"
        self.initial_delay = float(agent_cfg.get("mock_initial_delay_ms", 90)) / 1000.0
        self.chunk_delay = float(agent_cfg.get("mock_chunk_delay_ms", 28)) / 1000.0

    def stream(self, messages: list[dict], context: dict, cancel_event=None) -> Iterator[str]:
        if cancel_event is not None and cancel_event.is_set():
            return
        if self.initial_delay > 0:
            time.sleep(self.initial_delay)
        if cancel_event is not None and cancel_event.is_set():
            return
        if self.channel == "offline":
            raw = self._offline_response(context)
        else:
            raw = self._realtime_response(context)
        for chunk in make_chunks(raw):
            if cancel_event is not None and cancel_event.is_set():
                return
            yield chunk
            if self.chunk_delay > 0:
                time.sleep(self.chunk_delay)

    @staticmethod
    def _find_memory(memories: list[dict], predicate) -> dict | None:
        for memory in memories or []:
            if predicate(memory):
                return memory
        return None

    def _reply_text(self, message: str, memories: list[dict], context: dict) -> tuple[str, str]:
        text = (message or "").strip()
        working = context.get("working_memory") or {}
        focus = working.get("focus") or {}
        task_mem = self._find_memory(
            memories,
            lambda m: m.get("key") == "ppt_unfinished" or "未完成" in (m.get("tags") or [])
            or ("还剩" in m.get("content", "") and m.get("type") == "procedural"),
        )
        if "早餐" in text or "三明治" in text or ("吃" in text and "什么" in text):
            return (
                "记得你想少吃点外卖。要不做个简单的鸡蛋三明治？十分钟就能好，要我把步骤列给你吗？",
                "贴心",
            )
        if "无聊" in text:
            return "那换换心情？上次你说想看科幻电影，我们挑一部轻松的，边看边聊。", "轻快"
        if ("两点" in text or "14:00" in text or "14点" in text) and ("会" in text or "开会" in text):
            return (
                "记下了，下午两点项目会。要不要我先帮你把要同步的进度、汇报重点和可能被追问的问题列出来？",
                "可靠",
            )
        if any(word in text.lower() for word in ("乱", "怎么改", "怎么组织", "页面", "ppt")):
            return (
                "可以，我们先把这一页压成三步：先说现状，再放对比，最后落到结论。资料里的两组关键数据放在中间，会清楚很多。要我先写成页面提纲吗？",
                "认真",
            )
        if any(word in text for word in ("记得", "昨天", "进度", "还有多少", "没做完")):
            if task_mem:
                return f"记得呀。{task_mem['content']} 你想现在接着做，还是先让我帮你把资料汇总一下？", "温柔"
            return "我记得我们一起在推进这个方案。要我先帮你把当前进度理一遍吗？", "温柔"
        if any(word in text for word in ("累", "休息", "困", "歇")):
            return "那先停两分钟吧。站起来伸个懒腰，喝口水，我帮你把刚才的思路留着。", "轻声"
        if any(word in text for word in ("你好", "在吗", "嗨", "早上好", "下午好", "晚上好")):
            return "在呢，我一直都在。你说，我听着。", "轻快"
        if focus.get("task"):
            return (
                f"我在听。关于“{focus['task']}”，要不要我帮你把这件事拆成下一步？",
                "认真",
            )
        return "我在听。要不要我帮你把这件事拆成下一步？", "温暖"

    def _realtime_response(self, context: dict) -> str:
        event = context.get("event") or {}
        working = context.get("working_memory") or {}
        memories = context.get("memories") or []
        source = event.get("source", "")
        kind = event.get("kind", "")
        payload = event.get("payload") or {}
        user_message = context.get("user_message") or ""
        presence_before = context.get("presence_before", "unknown")
        period = context.get("time_period", "你好")
        is_direct = (
            context.get("channel_action") == "chat"
            or (source == "audio" and kind == "utterance")
            or source == "chat"
        )
        if is_direct:
            text, tone = self._reply_text(user_message or event.get("label", ""), memories, context)
            return _trigger("reply", "chat_reply", 1.0, 0.6, "回应用户的直接发言") + _speak(text, tone)

        task_mem = self._find_memory(
            memories,
            lambda m: m.get("key") == "ppt_unfinished" or "未完成" in (m.get("tags") or [])
            or ("还剩" in m.get("content", "") and m.get("type") == "procedural"),
        )
        habit_mem = self._find_memory(
            memories,
            lambda m: "45" in m.get("content", "") or "休息" in (m.get("tags") or []),
        )

        if source == "camera" and kind == "presence_enter":
            if presence_before == "away":
                return _trigger("proactive", "return_greeting", 0.9, 0.45, "用户回到桌前") + _speak(
                    "回来啦。刚才那页的脉络我还留着：先说现状，再放对比，最后落到结论。我们接着往下做？", "轻快"
                )
            if task_mem:
                text = f"{period}呀，我在呢。{task_mem['content']} 今天想先接着收尾，还是先聊两句？"
            else:
                text = f"{period}呀，我在呢。今天想先从哪件事开始？"
            return _trigger("proactive", "greeting", 0.9, 0.45, "用户来到电脑前，适合简短问候") + _speak(text)

        if source == "camera" and kind == "presence_leave":
            return _listen("用户离开桌前，保持安静，等用户回来再互动")

        if source == "screen" and kind == "app_focus":
            app = payload.get("app") or "工作软件"
            return _listen(f"用户正在专注使用 {app}，先不打断")

        if source == "screen" and kind == "page_switch":
            count = int((working.get("focus") or {}).get("page_switches", 0))
            if count >= 3:
                return _trigger(
                    "proactive", "focus_support", 0.86, 0.42,
                    f"同一页面已连续切换 {count} 次，可能需要帮助",
                ) + _speak("这一页是不是有点难组织？看你已经切了好几次了，要不要我帮你重新理一理逻辑？", "关切")
            return _listen(f"已观察到连续切页 {count} 次，继续判断，不急着打扰")

        if source in {"system", "camera"} and kind in {"long_idle", "focus_timeout", "inactivity"}:
            reminder_style = "轻轻提醒一句就好" if habit_mem else "提醒一下"
            return _trigger(
                "proactive", "rest_reminder", 0.82, 0.5, "已持续专注约 45 分钟",
            ) + _speak(
                f"已经专注一阵子啦，{reminder_style}：起来接杯水，顺便让眼睛歇半分钟？进度我帮你留着。", "轻声"
            )

        if source == "audio":
            return _listen("环境音平稳，无需回应")

        if source == "camera":
            return _listen("用户仍在桌前，状态平稳，无需打断")

        return _listen("当前信号无需主动开口")

    def _offline_response(self, context: dict) -> str:
        turns = context.get("dialogue") or []
        user_texts = [turn.get("text", "") for turn in turns if turn.get("role") == "user"]
        combined = "\n".join(user_texts).strip()
        working = context.get("working_memory") or {}
        focus = working.get("focus") or {}
        scope_text = "\n".join([combined, working.get("active_goal", ""), focus.get("task", ""), focus.get("app", "")])
        operations: list[dict] = []
        if combined:
            if re.search(r"ppt|方案|页面|第.{0,2}页", scope_text, re.I) and re.search(r"乱|怎么|重新|调整|梳理|组织", combined):
                operations.append({
                    "action": "upsert",
                    "type": "procedural",
                    "key": "ppt_page_logic",
                    "content": "当前方案 PPT 页面逻辑需要梳理；助手建议按“现状 → 对比 → 结论”组织，并把两组关键数据放在中间，待用户确认是否采用。",
                    "tags": ["PPT", "任务进度", "页面结构"],
                    "importance": 0.76,
                    "confidence": 0.84,
                    "reason": "用户明确反馈页面有点乱，并收到了具体整理建议",
                })
            if "竞品" in combined:
                operations.append({
                    "action": "upsert",
                    "type": "procedural",
                    "key": "competitor_analysis",
                    "content": "用户计划在项目方案中增加竞品分析，下一步需要整理产品功能差异并制作对比表。",
                    "tags": ["竞品分析", "待办", "方案"],
                    "importance": 0.82,
                    "confidence": 0.86,
                    "reason": "用户提出了新的方案任务",
                })
            if re.search(r"(下午|中午)?\s*(两点|2点|14[:：]00|14点).{0,12}(会|开会)|(开会|会议).{0,12}(两点|2点|14)", combined):
                operations.append({
                    "action": "upsert",
                    "type": "procedural",
                    "key": "meeting_1400",
                    "content": "今天下午两点有项目会，会前需要梳理要同步的进度、汇报重点和可能被追问的问题。",
                    "tags": ["会议", "下午两点", "待办"],
                    "importance": 0.8,
                    "confidence": 0.86,
                    "reason": "用户明确提到下午的项目会议",
                })
            if re.search(r"早餐|三明治", combined):
                operations.append({
                    "action": "upsert",
                    "type": "semantic",
                    "key": "breakfast_preference",
                    "content": "用户希望早餐简单省事、少吃外卖，对鸡蛋三明治这类十分钟内能完成的做法感兴趣。",
                    "tags": ["饮食", "早餐", "偏好"],
                    "importance": 0.64,
                    "confidence": 0.78,
                    "reason": "用户主动询问早餐建议",
                })
            pref_match = re.search(r"我(?:平时|一般|习惯|不太喜欢|不喜欢|喜欢)([^。！？\n]{2,40})", combined)
            if pref_match:
                pref_text = pref_match.group(0).strip()
                digest = hashlib.blake2b(pref_text.encode("utf-8"), digest_size=3).hexdigest()
                operations.append({
                    "action": "upsert",
                    "type": "semantic",
                    "key": f"user_preference_{digest}",
                    "content": f"用户自述：{pref_text}。",
                    "tags": ["用户自述", "偏好"],
                    "importance": 0.68,
                    "confidence": 0.8,
                    "reason": "用户明确表达个人偏好或习惯",
                })
            if not operations:
                last_text = next((t for t in reversed(user_texts) if t.strip()), "")
                date_key = datetime.now().strftime("%Y%m%d")
                operations.append({
                    "action": "upsert",
                    "type": "episodic",
                    "key": f"session_{date_key}_note",
                    "content": f"本次会话中，用户提到：“{last_text[:70]}”。",
                    "tags": ["会话记录"],
                    "importance": 0.55,
                    "confidence": 0.7,
                    "reason": "会话中出现了可保留的用户表达",
                })
            operations = operations[:5]
        raw = json.dumps({"operations": operations}, ensure_ascii=False, separators=(",", ":"))
        return raw


class OpenAICompatibleAdapter:
    """Streams from a local OpenAI-compatible /chat/completions endpoint.

    Works with common local gateways (vLLM, llama.cpp server, LM Studio, etc.).
    The CPM-o weights must be served locally or behind a local gateway.
    """

    mode = "local"
    adapter_name = "openai_compatible"

    def __init__(self, channel: str, model_cfg: dict):
        self.channel = channel
        self.base_url = str(model_cfg.get("base_url", "")).rstrip("/")
        chat_path = str(model_cfg.get("chat_path", "/chat/completions"))
        if not chat_path.startswith("/"):
            chat_path = "/" + chat_path
        self.endpoint = self.base_url + chat_path if self.base_url else ""
        self.model = str(model_cfg.get("model", "MiniCPM-o-4_5"))
        self.api_key = str(model_cfg.get("api_key", "local"))
        self.timeout = float(model_cfg.get("timeout_seconds", 45))
        self.temperature = float(model_cfg.get("temperature", 0.3))
        self.max_tokens = int(model_cfg.get("max_tokens", 512))
        self.extra_body = dict(model_cfg.get("extra_body") or {})

    @staticmethod
    def _extract_content(payload: dict) -> str:
        if payload.get("error"):
            error = payload["error"]
            message = error.get("message") if isinstance(error, dict) else str(error)
            raise RuntimeError(f"本地模型返回错误: {message}")
        choices = payload.get("choices") or []
        if not choices:
            return ""
        choice = choices[0] or {}
        message = choice.get("delta") or choice.get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and item.get("type") in {"text", "output_text", None}:
                    parts.append(str(item.get("text", "")))
            return "".join(parts)
        return ""

    def stream(self, messages: list[dict], context: dict, cancel_event=None) -> Iterator[str]:
        if not self.endpoint:
            raise RuntimeError("本地模型 base_url 未配置")
        if cancel_event is not None and cancel_event.is_set():
            raise GenerationCancelled()
        body = {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }
        body.update(self.extra_body)
        request = urllib.request.Request(
            self.endpoint,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "text/event-stream, application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            response = urllib.request.urlopen(request, timeout=self.timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise RuntimeError(f"本地模型返回 HTTP {exc.code}: {detail}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"无法连接本地模型服务 {self.endpoint}: {exc.reason}") from exc

        saw_sse = False
        plain_lines: list[str] = []
        try:
            with response:
                for raw_line in response:
                    if cancel_event is not None and cancel_event.is_set():
                        raise GenerationCancelled()
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    if line.startswith("data:"):
                        saw_sse = True
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            payload = json.loads(data)
                        except json.JSONDecodeError as exc:
                            raise RuntimeError(f"无法解析本地模型的 SSE 数据: {data[:160]}") from exc
                        text = self._extract_content(payload)
                        if text:
                            yield text
                        continue
                    if line.startswith((":", "event:", "id:", "retry:")):
                        continue
                    if not saw_sse:
                        plain_lines.append(line)
                        try:
                            payload = json.loads("\n".join(plain_lines))
                        except json.JSONDecodeError:
                            continue
                        plain_lines = []
                        text = self._extract_content(payload)
                        if text:
                            yield text
                        break
        except GenerationCancelled:
            raise
        finally:
            try:
                response.close()
            except Exception:
                pass


def _build_extraction_adapter(config: dict):
    """Build the offline memory-extraction adapter.

    ``reuse_offline`` keeps the legacy behaviour (same channel/model family as
    the main offline model, e.g. CPM-o or the mock simulator). Setting
    ``memory.extraction.provider`` to ``openai_compatible`` points extraction at
    a separate local lightweight text model (for example Qwen2.5-1.5B-Instruct)
    without touching realtime calls.
    """
    from .remote_model import build_minicpm_adapter, is_minicpm_provider

    extraction = extraction_config(config)
    provider = str(extraction.get("provider", "reuse_offline")).lower()
    agent_cfg = config.get("agent", {})
    if provider == "reuse_offline":
        model_cfg = config["model"]
        model_provider = str(model_cfg.get("provider", "mock")).lower()
        if model_provider == "mock":
            return MockModelAdapter("offline", agent_cfg)
        if model_provider == "hackson":
            from .hackson_model import HacksonAdapter
            return HacksonAdapter("offline", config)
        if is_minicpm_provider(model_provider):
            return build_minicpm_adapter("offline", config)
        if model_provider in {"openai", "openai_compatible", "local"}:
            return OpenAICompatibleAdapter("offline", model_cfg["offline"])
        raise ValueError(f"不支持的 model.provider: {model_provider}")
    if provider == "mock":
        return MockModelAdapter("offline", agent_cfg)
    if is_minicpm_provider(provider):
        merged = {**config["model"].get("realtime", {}), **extraction}
        from .remote_model import MiniCPMRealtimeAdapter
        return MiniCPMRealtimeAdapter("offline", merged)
    if provider in {"openai", "openai_compatible", "local"}:
        return OpenAICompatibleAdapter("offline", extraction)
    raise ValueError(f"不支持的 memory.extraction.provider: {provider}")


def build_adapters(config: dict) -> tuple[object, object]:
    """Return (realtime_main_adapter, offline_memory_extraction_adapter)."""
    from .remote_model import build_minicpm_adapter, is_minicpm_provider

    model_cfg = config["model"]
    provider = str(model_cfg.get("provider", "mock")).lower()
    if provider == "mock":
        realtime = MockModelAdapter("realtime", config.get("agent", {}))
    elif provider == "hackson":
        from .hackson_model import HacksonAdapter
        realtime = HacksonAdapter("realtime", config)
    elif is_minicpm_provider(provider):
        realtime = build_minicpm_adapter("realtime", config)
    elif provider in {"openai", "openai_compatible", "local"}:
        realtime = OpenAICompatibleAdapter("realtime", model_cfg["realtime"])
    else:
        raise ValueError(f"不支持的 model.provider: {provider}")
    return realtime, _build_extraction_adapter(config)
