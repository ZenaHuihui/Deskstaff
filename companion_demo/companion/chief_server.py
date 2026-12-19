"""HTTP routes for the Chief developer console, A2A demo agent and SSE stream."""
from __future__ import annotations

import json
import queue
import re
from urllib.parse import parse_qs

from . import dashboard
from .hackson_model import ModelBusy
from .chief import IMPLEMENTATION_VERSION, IMPLEMENTATION_VERSION_LABEL
from .memory_service import MemoryBackendError
from .personas import PERSONA_SCHEMA, PersonaValidationError

TASK_ID_RE = re.compile(r"^/api/chief/tasks/([A-Za-z0-9_\-]+)$")
TASK_CANCEL_RE = re.compile(r"^/api/chief/tasks/([A-Za-z0-9_\-]+)/cancel$")
APPROVAL_ACTION_RE = re.compile(r"^/api/chief/approvals/([A-Za-z0-9_\-]+)/(approve|reject)$")
TRIAL_ACTION_RE = re.compile(r"^/api/chief/personas/trials/([A-Za-z0-9_\-]+)(?:/(adopt|eliminate))?$")
GRANT_REVOKE_RE = re.compile(r"^/api/chief/grants/([A-Za-z0-9_\-]+)/revoke$")
JOB_RESPOND_RE = re.compile(r"^/api/chief/jobs/([A-Za-z0-9_\-]+)/respond$")
SESSION_MESSAGES_RE = re.compile(r"^/api/chief/sessions/([A-Za-z0-9_\-]+)/messages$")
ARTIFACT_RE = re.compile(r"^/api/chief/artifacts/([A-Za-z0-9_\-]+)$")
PERSONA_ID_RE = re.compile(r"^/api/chief/personas/([a-z][a-z0-9_-]{1,47})$")
RT_SESSION_RE = re.compile(r"^/api/chief/realtime/sessions/([A-Za-z0-9_\-]+)$")
RT_INPUTS_RE = re.compile(r"^/api/chief/realtime/sessions/([A-Za-z0-9_\-]+)/inputs$")
RT_CLOSE_RE = re.compile(r"^/api/chief/realtime/sessions/([A-Za-z0-9_\-]+)/close$")
RT_INPUT_AUDIO_RE = re.compile(r"^/api/chief/realtime/sessions/([A-Za-z0-9_\-]+)/input/audio$")
RT_INPUT_VIDEO_RE = re.compile(r"^/api/chief/realtime/sessions/([A-Za-z0-9_\-]+)/input/video$")
RT_INPUT_APPEND_RE = re.compile(r"^/api/chief/realtime/sessions/([A-Za-z0-9_\-]+)/input/append$")
RT_EVENTS_RE = re.compile(r"^/api/chief/realtime/sessions/([A-Za-z0-9_\-]+)/events$")
RT_STREAM_RE = re.compile(r"^/api/chief/realtime/sessions/([A-Za-z0-9_\-]+)/stream$")


def _serve_chief_sse(handler, chief):
    hub = chief.hub
    subscriber = hub.subscribe()
    handler.close_connection = True
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache, no-transform")
        handler.send_header("Connection", "keep-alive")
        handler.send_header("X-Accel-Buffering", "no")
        handler._write_cors_headers()
        handler.end_headers()
        handler.wfile.write(b": connected to chief console\n\n")
        handler.wfile.flush()
        while not handler.server.stop_event.is_set():
            try:
                event = subscriber.get(timeout=10)
            except queue.Empty:
                handler.wfile.write(b": ping\n\n")
                handler.wfile.flush()
                continue
            if not isinstance(event, dict):
                continue
            seq = event.get("seq", 0)
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            handler.wfile.write(f"id: {seq}\ndata: {payload}\n\n".encode("utf-8"))
            handler.wfile.flush()
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass
    finally:
        hub.unsubscribe(subscriber)


def _chat_stream(handler, chief, interaction=None, **kwargs):
    """Only the requesting client receives this conversation's text."""
    started = False

    def emit(event, **fields):
        nonlocal started
        if not started:
            handler.close_connection = True
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Connection", "close")
            handler.send_header("X-Accel-Buffering", "no")
            handler.end_headers()
            started = True
        data = json.dumps({"event": event, **fields}, ensure_ascii=False)
        handler.wfile.write(f"data: {data}\n\n".encode())
        handler.wfile.flush()

    try:
        result = chief.chat(**kwargs, on_delta=lambda text: emit("delta", text=text))
        if result.get("session_id") == "main" and (result.get("task") or {}).get("state") != "FAILED":
            result.update(dashboard.record_chat(chief, interaction, kwargs["message"]))
        emit("done", **result)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        return
    except Exception:
        if not started:
            raise
        try:
            emit("error", message="本轮推理中断")
        except OSError:
            pass


def _client_contract() -> dict:
    """Machine-readable contract for external user-facing clients (not the developer console)."""
    endpoints = [
        {"group": "meta", "method": "GET", "path": "/api/chief/health", "summary": "健康检查、版本、模型/Embedding 状态"},
        {"group": "meta", "method": "GET", "path": "/api/chief/system/status", "summary": "完整运行状态（模型、Embedding、人格、双工能力、统计）"},
        {"group": "meta", "method": "GET", "path": "/api/chief/bootstrap", "summary": "开发者控制台引导数据（真实客户端可不用）"},
        {"group": "meta", "method": "GET", "path": "/api/chief/client-contract", "summary": "本接入契约（机器可读）"},
        {"group": "personas", "method": "GET", "path": "/api/chief/personas", "summary": "人格目录（内置 + 自定义）"},
        {"group": "personas", "method": "GET", "path": "/api/chief/personas/schema", "summary": "chief.persona/v1 JSON Schema 与示例"},
        {"group": "personas", "method": "GET", "path": "/api/chief/personas/{id}", "summary": "导出某人格的标准 JSON 定义"},
        {"group": "personas", "method": "POST", "path": "/api/chief/personas/validate", "summary": "校验人格 JSON（不保存）"},
        {"group": "personas", "method": "POST", "path": "/api/chief/personas", "summary": "新建/覆盖自定义人格"},
        {"group": "personas", "method": "PUT", "path": "/api/chief/personas/{id}", "summary": "更新自定义人格"},
        {"group": "personas", "method": "DELETE", "path": "/api/chief/personas/{id}", "summary": "删除自定义人格"},
        {"group": "personas", "method": "POST", "path": "/api/chief/personas/active", "summary": "切换当前人格 {persona_id}"},
        {"group": "personas", "method": "POST", "path": "/api/chief/personas/trials", "summary": "发起试聘 {persona_id}"},
        {"group": "personas", "method": "POST", "path": "/api/chief/personas/trials/{id}/adopt", "summary": "录用试聘人格"},
        {"group": "personas", "method": "POST", "path": "/api/chief/personas/trials/{id}/eliminate", "summary": "淘汰并销毁试聘会话"},
        {"group": "chat", "method": "POST", "path": "/api/chief/chat/stream", "summary": "工作台 SSE 流式对话与数值人格注入"},
        {"group": "dashboard", "method": "GET", "path": "/api/chief/dashboard/state", "summary": "工作台状态与人格基准"},
        {"group": "dashboard", "method": "POST", "path": "/api/chief/dashboard/interaction", "summary": "语音记忆与行为反馈"},
        {"group": "dashboard", "method": "PATCH", "path": "/api/chief/dashboard/adaptation", "summary": "人格演化与记忆开关"},
        {"group": "chat", "method": "POST", "path": "/api/chief/chat", "summary": "对话/立项 {message, session_id?, force_channel?}"},
        {"group": "chat", "method": "GET", "path": "/api/chief/sessions/main", "summary": "主会话与消息历史"},
        {"group": "chat", "method": "GET", "path": "/api/chief/sessions/{id}/messages", "summary": "指定会话（含试聘）消息"},
        {"group": "tasks", "method": "GET", "path": "/api/chief/tasks", "summary": "任务列表"},
        {"group": "tasks", "method": "GET", "path": "/api/chief/tasks/{id}", "summary": "任务详情（步骤/审批/Job/产物）"},
        {"group": "tasks", "method": "POST", "path": "/api/chief/tasks/{id}/cancel", "summary": "取消任务"},
        {"group": "tasks", "method": "GET", "path": "/api/chief/approvals?state=pending", "summary": "审批列表"},
        {"group": "tasks", "method": "POST", "path": "/api/chief/approvals/{id}/approve", "summary": "批准外部委派"},
        {"group": "tasks", "method": "POST", "path": "/api/chief/approvals/{id}/reject", "summary": "拒绝外部委派"},
        {"group": "a2a", "method": "GET", "path": "/api/chief/agents", "summary": "外部智能体注册表"},
        {"group": "a2a", "method": "POST", "path": "/api/chief/agents", "summary": "登记 Agent Card {card_url}"},
        {"group": "a2a", "method": "GET", "path": "/api/chief/grants", "summary": "授权列表"},
        {"group": "a2a", "method": "POST", "path": "/api/chief/grants/{id}/revoke", "summary": "撤销授权"},
        {"group": "a2a", "method": "GET", "path": "/api/chief/jobs", "summary": "外部任务列表"},
        {"group": "a2a", "method": "POST", "path": "/api/chief/jobs/{id}/respond", "summary": "回答 NEEDS_INPUT 的外部任务"},
        {"group": "a2a", "method": "GET", "path": "/api/chief/audit", "summary": "出站审计与哈希链校验"},
        {"group": "a2a", "method": "GET", "path": "/api/chief/artifacts", "summary": "产物/隔离区结果"},
        {"group": "memory", "method": "GET", "path": "/api/chief/memories", "summary": "长期记忆列表"},
        {"group": "memory", "method": "POST", "path": "/api/chief/memory/search", "summary": "记忆检索 {query, top_k?, type?}"},
        {"group": "memory", "method": "POST", "path": "/api/chief/memory/consolidate", "summary": "离线整理长期记忆"},
        {"group": "realtime", "method": "GET", "path": "/api/chief/realtime/capabilities", "summary": "双工能力、采样格式、时长上限、端点"},
        {"group": "realtime", "method": "POST", "path": "/api/chief/realtime/sessions", "summary": "创建 audio/video 双工会话"},
        {"group": "realtime", "method": "GET", "path": "/api/chief/realtime/sessions", "summary": "会话列表"},
        {"group": "realtime", "method": "GET", "path": "/api/chief/realtime/sessions/{id}", "summary": "会话快照/统计"},
        {"group": "realtime", "method": "PATCH", "path": "/api/chief/realtime/sessions/{id}/inputs", "summary": "运行时开关 {audio?, video?, force_listen?, max_slice_nums?}"},
        {"group": "realtime", "method": "POST", "path": "/api/chief/realtime/sessions/{id}/input/append", "summary": "流式输入 {audio?, video_frames?, force_listen?, max_slice_nums?}"},
        {"group": "realtime", "method": "POST", "path": "/api/chief/realtime/sessions/{id}/input/audio", "summary": "仅音频流片段 {audio}"},
        {"group": "realtime", "method": "POST", "path": "/api/chief/realtime/sessions/{id}/input/video", "summary": "仅视频帧 {video_frames}（video 模式）"},
        {"group": "realtime", "method": "GET", "path": "/api/chief/realtime/sessions/{id}/events?after=0&limit=200", "summary": "事件轮询（seq 单调递增）"},
        {"group": "realtime", "method": "GET", "path": "/api/chief/realtime/sessions/{id}/stream?after=0", "summary": "会话 SSE（text/event-stream，支持 Last-Event-ID）"},
        {"group": "realtime", "method": "POST", "path": "/api/chief/realtime/sessions/{id}/close", "summary": "关闭会话 {reason?}"},
        {"group": "proactive", "method": "GET", "path": "/api/chief/proactive/capabilities", "summary": "主动行为侦测台能力与当前模型信息"},
        {"group": "proactive", "method": "GET", "path": "/api/chief/proactive/scenarios", "summary": "演示剧本五幕场景、实时双工感知时间线与检测点（含 expected 供页面评分）"},
        {"group": "proactive", "method": "POST", "path": "/api/chief/proactive/evaluate", "summary": "回放到指定检测点并调用模型侦测 {scenario_id, checkpoint_id?, persona_id?, use_memories?, image?}"},
        {"group": "proactive", "method": "POST", "path": "/api/chief/proactive/run", "summary": "一次跑完某场景的全部检测点并汇总通过率"},
        {"group": "proactive", "method": "GET", "path": "/api/chief/proactive/runs", "summary": "最近检测记录与统计（持久化于 chief_proactive_runs）"},
        {"group": "proactive", "method": "GET", "path": "/api/chief/proactive/runs/{id}", "summary": "单次检测详情（原始输出、检查项、提示词）"},
        {"group": "proactive", "method": "GET", "path": "/api/chief/proactive/live/{session_id}", "summary": "实时双工会话的主动行为观察状态（真实流感知信号、事件时间线、pending 观察、双工模型输出判定结果）"},
        {"group": "proactive", "method": "POST", "path": "/api/chief/proactive/live/{session_id}/start", "summary": "配置实时双工观察（scenario_id?, auto?, still_threshold_seconds?, wait_timeout_seconds?, quiet_window_seconds?, voice_rms?）；主动规则在创建会话时写入双工 system_prompt"},
        {"group": "proactive", "method": "POST", "path": "/api/chief/proactive/live/{session_id}/stop", "summary": "停止该双工会话的实时观察"},
        {"group": "proactive", "method": "POST", "path": "/api/chief/proactive/live/{session_id}/cue", "summary": "手动标记『我已按演绎脚本完成该动作』并开始观察双工模型自身是否响应（/evaluate 为同义别名）"},
        {"group": "events", "method": "GET", "path": "/api/chief/stream", "summary": "全局 SSE：task/approval/job/agent/grant/duplex/proactive 等事件"},
        {"group": "demo-a2a", "method": "GET", "path": "/demo-agent/.well-known/agent-card.json", "summary": "内置演示 Research Agent 的 Agent Card"},
        {"group": "demo-a2a", "method": "POST", "path": "/demo-a2a", "summary": "A2A v1.0 JSON-RPC 端点（SendMessage/GetTask/CancelTask）"},
    ]
    return {
        "service": "chief-of-staff-backend",
        "version": IMPLEMENTATION_VERSION,
        "version_label": IMPLEMENTATION_VERSION_LABEL,
        "audience": "external user-facing frontend/client programs; /chief and /chief/debug are developer consoles only",
        "base_url": "http://127.0.0.1:<server.port>",
        "transports": ["HTTP/1.1 JSON", "SSE (text/event-stream)"],
        "auth": "本地回环联调无内置鉴权；不要暴露到公网。需要时在反向代理层加鉴权。",
        "cors": {
            "auto_allowed": ["http://localhost:<any>", "http://127.0.0.1:<any>", "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"],
            "extra_config": "server.cors_origins",
            "preflight": "OPTIONS 返回 204 + Access-Control-Allow-*（仅允许上述来源）",
        },
        "error_format": {"error": {"code": "string", "message": "string", "errors": ["optional validation errors"]}},
        "persona_protocol": PERSONA_SCHEMA,
        "realtime": {
            "modes": ["audio", "video"],
            "limits": {"audio_seconds": 600, "video_seconds": 300},
            "input_batching": {
                "audio_window_seconds": 1.0, "audio_window_bytes": 64000,
                "audio_partial_flush_seconds": 1.0, "audio_min_interval_ms": 850,
                "video_requires_audio": True, "video_frames_per_window_default": 1,
                "note": "客户端可小片上传；后端合并为约 1s 窗口后才发一次上游 input.append（每个 append 对应一次 Omni-Flow 时间片），且每次 append 必带 audio；视频帧只随音频窗口发送（默认每个窗口只带最新 1 帧，约 1 fps），无麦克风音频时后端用 1s 静音窗口承载画面。",
            },
            "timeouts_seconds": {"connect": 30, "max_queue_wait": 240, "send_frame": 60, "read_frame": 60},
            "audio_input": {"encoding": "base64", "dtype": "float32", "endian": "little", "sample_rate": 16000, "channels": 1},
            "video_input": {"encoding": "base64", "format": "jpeg", "max_frames_per_call": 8, "max_frame_bytes": 2097152},
            "audio_output": {"encoding": "base64", "dtype": "float32", "endian": "little", "sample_rate": 24000, "channels": 1},
            "duplex_events": ["queue", "session.created", "input.sent", "inputs.updated", "output.listen", "output.text", "output.audio", "reconnecting", "session.recreated", "error", "closed"],
            "duplex_reconnect": {"auto": True, "max_attempts": 3, "delay_ms_base": 300,
                                 "local_session_preserved": True, "covers_send_failure": True},
            "duplex_continue": {"auto_continue_default": True, "duration_default_seconds": {"audio": 600, "video": 300},
                                "note": "duration_seconds 到点时若 auto_continue=true 则不关闭本地会话，而是自动轮换新的上游会话并发布 reconnecting(rotating=true)+session.recreated(rotated=true)；官方单会话上限 audio 600s / video 300s，轮换后模型不保留旧上下文"},
            "global_events": ["task.created", "task.planned", "task.updated", "approval.created", "approval.approved", "approval.rejected", "job.created", "job.updated", "artifact.quarantined", "duplex.created", "duplex.closed", "duplex.error", "persona.updated", "trial.started", "memory.consolidated"],
        },
        "docs": ["docs/CLIENT_API.md", "docs/CHIEF_DEMO.md"],
        "endpoints": endpoints,
    }


def _bootstrap(chief) -> dict:
    main_session = chief._ensure_main_session()
    catalog = chief.persona_catalog()
    return {
        "status": chief.system_status(),
        "personas": catalog["personas"],
        "persona_protocol": catalog["protocol"],
        "persona_custom_dir": catalog["custom_dir"],
        "invalid_custom_personas": catalog["invalid_custom"],
        "trials": chief.list_trials(),
        "main_session": main_session,
        "messages": chief.list_messages("main", limit=120),
        "tasks": chief.list_tasks(20),
        "approvals": chief.list_approvals()[:30],
        "agents": chief.list_agents(),
        "grants": chief.list_grants(),
        "jobs": chief.list_jobs(30),
        "audits": chief.list_egress_audits(60),
        "artifacts": chief.list_artifacts(limit=30),
        "memories": chief.store.get_memories(limit=40),
        "realtime": chief.realtime_capabilities(),
        "realtime_sessions": chief.list_realtime_sessions(12),
    }


def _persona_spec_from_body(data):
    if isinstance(data, dict):
        if isinstance(data.get("spec"), dict):
            return data["spec"]
        if isinstance(data.get("persona"), dict):
            return data["persona"]
    return data


def _serve_duplex_sse(handler, chief, session_id: str, after: int):
    chief.get_realtime_session(session_id)  # raises KeyError -> handled by caller? validate before response below
    live = chief._get_live_realtime(session_id)
    if live is None:
        raise ValueError("该实时会话已结束，无法订阅实时事件（可通过 /events 查看有限历史）")
    subscriber = live.subscribe()
    handler.close_connection = True
    last_seq = max(0, int(after))
    try:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("Cache-Control", "no-cache, no-transform")
        handler.send_header("Connection", "keep-alive")
        handler.send_header("X-Accel-Buffering", "no")
        handler._write_cors_headers()
        handler.end_headers()
        handler.wfile.write(b": connected to duplex session\n\n")
        handler.wfile.flush()
        backlog, _latest = live.events_after(after=last_seq, limit=500)
        for event in backlog:
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            handler.wfile.write(f"id: {event['seq']}\ndata: {payload}\n\n".encode("utf-8"))
            last_seq = max(last_seq, int(event["seq"]))
        handler.wfile.flush()
        while not handler.server.stop_event.is_set() and not (live.finalized and last_seq >= live.next_seq):
            try:
                event = subscriber.get(timeout=10)
            except queue.Empty:
                if live.finalized and last_seq >= live.next_seq:
                    break
                handler.wfile.write(b": ping\n\n")
                handler.wfile.flush()
                continue
            seq = int(event.get("seq", 0))
            if seq <= last_seq:
                continue
            payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
            handler.wfile.write(f"id: {seq}\ndata: {payload}\n\n".encode("utf-8"))
            handler.wfile.flush()
            last_seq = seq
            if event.get("type") == "closed" and last_seq >= live.next_seq:
                break
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass
    finally:
        live.unsubscribe(subscriber)


def _dispatch_demo_agent(handler, method: str, path: str) -> bool:
    agent = getattr(handler.server, "demo_agent", None)
    if agent is None:
        return False
    if path == "/demo-agent/.well-known/agent-card.json":
        if method != "GET":
            handler._safe_error(405, "请求方法不支持", "method_not_allowed")
            return True
        port = handler.server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        handler._send_json(200, agent.card(base))
        return True
    if path == "/demo-a2a":
        if method != "POST":
            handler._safe_error(405, "请求方法不支持", "method_not_allowed")
            return True
        body = handler._read_json()
        handler._send_json(200, agent.handle_rpc(body))
        return True
    return False


def dispatch_chief_routes(handler, method: str, path: str, query: dict) -> bool:
    """Return True when the path belongs to the chief demo (handled or error sent)."""
    if path.startswith("/demo-agent/") or path == "/demo-a2a":
        if _dispatch_demo_agent(handler, method, path):
            return True
        handler._safe_error(404, "演示外部智能体未启用", "not_found")
        return True

    chief = getattr(handler.server, "chief", None)
    if chief is None:
        if path.startswith("/api/chief/") or path in {"/chief", "/chief/"}:
            handler._safe_error(404, "幕僚服务未启用；请使用 run_chief.py 启动", "not_found")
            return True
        return False
    if not path.startswith("/api/chief/"):
        return False

    try:
        if path.startswith("/api/chief/dashboard/"):
            body = handler._read_json() if method in ("POST", "PATCH") else {}
            result = dashboard.handle(chief, method, path.removeprefix("/api/chief/dashboard"), query, body)
            handler._send_json(200, result)
            return True
        # ------------------------------------------------------------ GET
        if method == "GET":
            if path == "/api/chief/stream":
                _serve_chief_sse(handler, chief)
                return True
            if path == "/api/chief/health":
                status = chief.system_status()
                embedder = chief.memory.embedder
                embedding_ready = (embedder.service_ready() if hasattr(embedder, "service_ready")
                                   else not status["embedding"].get("is_fallback", True))
                handler._send_json(200, {
                    "ok": True, "service": "chief-of-staff-demo", "version": IMPLEMENTATION_VERSION,
                    "version_label": IMPLEMENTATION_VERSION_LABEL, "persona_protocol": PERSONA_SCHEMA,
                    "model_provider": status["model"]["provider"],
                    "model_adapter": status["model"]["realtime"].get("adapter"),
                    "embedding_provider": status["embedding"].get("provider"),
                    "embedding_model": status["embedding"].get("model"),
                    "embedding_ready": embedding_ready,
                    "active_persona": status["persona"]["active_id"],
                    "counts": status["counts"],
                    "subscribers": chief.hub.subscriber_count(),
                })
                return True
            if path == "/api/chief/bootstrap":
                handler._send_json(200, _bootstrap(chief))
                return True
            if path == "/api/chief/system/status":
                handler._send_json(200, chief.system_status())
                return True
            if path == "/api/chief/proactive/capabilities":
                handler._send_json(200, chief.proactive_capabilities())
                return True
            if path == "/api/chief/proactive/scenarios":
                handler._send_json(200, chief.proactive_scenarios())
                return True
            if path == "/api/chief/proactive/runs":
                raw_limit = (query.get("limit") or ["30"])[0]
                try:
                    limit = max(1, min(200, int(raw_limit)))
                except ValueError as exc:
                    raise ValueError("limit 参数无效") from exc
                scenario_id = ((query.get("scenario_id") or [""])[0] or "").strip() or None
                handler._send_json(200, chief.list_proactive_runs(limit=limit, scenario_id=scenario_id))
                return True
            if path.startswith("/api/chief/proactive/runs/"):
                handler._send_json(200, {"run": chief.get_proactive_run(path.rsplit("/", 1)[-1])})
                return True
            if path.startswith("/api/chief/proactive/live/"):
                rest = path[len("/api/chief/proactive/live/"):]
                if rest.endswith("/start") or rest.endswith("/stop") or rest.endswith("/evaluate") or rest.endswith("/cue"):
                    raise ValueError("该实时侦测操作需要使用 POST")
                handler._send_json(200, chief.proactive_live_state(rest))
                return True
            if path == "/api/chief/client-contract":
                contract = _client_contract()
                host = handler.headers.get("Host") or f"127.0.0.1:{handler.server.server_address[1]}"
                contract["base_url"] = f"http://{host}"
                handler._send_json(200, contract)
                return True
            if path == "/api/chief/personas":
                handler._send_json(200, chief.persona_catalog())
                return True
            if path == "/api/chief/personas/schema":
                handler._send_json(200, chief.persona_schema())
                return True
            if path == "/api/chief/personas/trials":
                handler._send_json(200, {"trials": chief.list_trials()})
                return True
            if path == "/api/chief/realtime/capabilities":
                handler._send_json(200, chief.realtime_capabilities())
                return True
            if path == "/api/chief/realtime/sessions":
                handler._send_json(200, {"sessions": chief.list_realtime_sessions(40),
                                         "capabilities": chief.realtime_capabilities()})
                return True
            match = RT_EVENTS_RE.match(path)
            if match:
                try:
                    after = max(0, int((query.get("after") or ["0"])[0]))
                    limit = max(1, min(1000, int((query.get("limit") or ["200"])[0])))
                except ValueError as exc:
                    raise ValueError("after/limit 参数无效") from exc
                handler._send_json(200, chief.realtime_session_events(match.group(1), after=after, limit=limit))
                return True
            match = RT_STREAM_RE.match(path)
            if match:
                raw_after = (query.get("after") or [None])[0] or handler.headers.get("Last-Event-ID") or "0"
                try:
                    after = max(0, int(raw_after))
                except (ValueError, TypeError):
                    after = 0
                _serve_duplex_sse(handler, chief, match.group(1), after)
                return True
            match = RT_SESSION_RE.match(path)
            if match:
                handler._send_json(200, {"session": chief.get_realtime_session(match.group(1))})
                return True
            match = PERSONA_ID_RE.match(path)
            if match:
                handler._send_json(200, chief.get_persona_spec(match.group(1)))
                return True
            if path == "/api/chief/sessions/main":
                session = chief._ensure_main_session()
                handler._send_json(200, {"session": session, "messages": chief.list_messages("main", limit=200)})
                return True
            match = SESSION_MESSAGES_RE.match(path)
            if match:
                session = chief._get_session(match.group(1))
                handler._send_json(200, {"session": session, "messages": chief.list_messages(match.group(1), limit=300)})
                return True
            if path == "/api/chief/tasks":
                handler._send_json(200, {"tasks": chief.list_tasks(60)})
                return True
            match = TASK_ID_RE.match(path)
            if match:
                handler._send_json(200, {"task": chief.get_task(match.group(1))})
                return True
            if path == "/api/chief/approvals":
                state = (query.get("state") or [None])[0]
                if state in {"", "all"}:
                    state = None
                handler._send_json(200, {"approvals": chief.list_approvals(state)})
                return True
            if path == "/api/chief/agents":
                handler._send_json(200, {"agents": chief.list_agents()})
                return True
            if path == "/api/chief/grants":
                handler._send_json(200, {"grants": chief.list_grants()})
                return True
            if path == "/api/chief/jobs":
                handler._send_json(200, {"jobs": chief.list_jobs(60)})
                return True
            if path == "/api/chief/audit":
                handler._send_json(200, {"audits": chief.list_egress_audits(120), "chain": chief.verify_audit_chain()})
                return True
            if path == "/api/chief/artifacts":
                task_id = (query.get("task_id") or [None])[0]
                handler._send_json(200, {"artifacts": chief.list_artifacts(task_id=task_id, limit=60)})
                return True
            match = ARTIFACT_RE.match(path)
            if match:
                handler._send_json(200, {"artifact": chief.get_artifact(match.group(1))})
                return True
            if path == "/api/chief/memories":
                type_ = (query.get("type") or [None])[0]
                if type_ in {"", "all", "none"}:
                    type_ = None
                if type_ is not None and type_ not in {"semantic", "episodic", "procedural"}:
                    raise ValueError("type 参数无效")
                q = (query.get("q") or [""])[0]
                try:
                    limit = max(1, min(300, int((query.get("limit") or ["80"])[0])))
                except ValueError as exc:
                    raise ValueError("limit 参数无效") from exc
                handler._send_json(200, chief.list_memories(type_=type_, q=q, limit=limit))
                return True
            if path == "/api/chief/memory/status":
                handler._send_json(200, chief.memory_status())
                return True
            handler._safe_error(404, "接口不存在", "not_found")
            return True

        # ------------------------------------------------------------ POST etc.
        if path in {"/api/chief/chat", "/api/chief/chat/stream"}:
            data = handler._read_json()
            message = data.get("message")
            if not isinstance(message, str):
                raise ValueError("message 必须是字符串")
            if "personality" in data and not isinstance(data["personality"], dict):
                raise ValueError("personality 必须是完整的五维对象")
            options = dict(message=message, session_id=data.get("session_id"),
                           force_channel=data.get("force_channel"), personality=data.get("personality"))
            if "image" in data:
                options["image"] = data["image"]
            if "image_source" in data:
                options["image_source"] = data["image_source"]
            dashboard.resolve_chat(chief, data.get("interaction"), options)
            if path.endswith("/stream"):
                _chat_stream(handler, chief, interaction=data.get("interaction"), **options)
            else:
                result = chief.chat(**options)
                if result.get("session_id") == "main" and (result.get("task") or {}).get("state") != "FAILED":
                    result.update(dashboard.record_chat(chief, data.get("interaction"), message))
                handler._send_json(200, result)
            return True
        if path == "/api/chief/personas/active":
            data = handler._read_json()
            handler._send_json(200, chief.set_active_persona(str(data.get("persona_id") or "")))
            return True
        if method == "POST" and path == "/api/chief/personas/trials":
            data = handler._read_json()
            handler._send_json(201, chief.start_trial(str(data.get("persona_id") or "")))
            return True
        if method == "POST" and path == "/api/chief/personas/validate":
            data = handler._read_json()
            handler._send_json(200, chief.validate_persona(_persona_spec_from_body(data)))
            return True
        if method == "POST" and path == "/api/chief/personas":
            data = handler._read_json()
            saved = chief.save_custom_persona(_persona_spec_from_body(data))
            handler._send_json(201, saved)
            return True
        match = PERSONA_ID_RE.match(path)
        if match and method in {"PUT", "PATCH", "DELETE"}:
            persona_id = match.group(1)
            if method == "DELETE":
                handler._read_json()
                handler._send_json(200, chief.delete_custom_persona(persona_id))
                return True
            data = handler._read_json()
            saved = chief.save_custom_persona(_persona_spec_from_body(data), persona_id=persona_id)
            handler._send_json(200, saved)
            return True
        if method == "POST" and path == "/api/chief/realtime/sessions":
            data = handler._read_json()
            handler._send_json(201, {"session": chief.create_realtime_session(data),
                                     "capabilities": chief.realtime_capabilities()})
            return True
        match = RT_INPUTS_RE.match(path)
        if match and method in {"PATCH", "POST"}:
            data = handler._read_json()
            handler._send_json(200, {"session": chief.update_realtime_inputs(match.group(1), data)})
            return True
        match = RT_INPUT_AUDIO_RE.match(path)
        if match and method == "POST":
            data = handler._read_json()
            result = chief.append_realtime_audio(match.group(1), data)
            handler._send_json(200, result)
            return True
        match = RT_INPUT_VIDEO_RE.match(path)
        if match and method == "POST":
            data = handler._read_json()
            result = chief.append_realtime_video(match.group(1), data)
            handler._send_json(200, result)
            return True
        match = RT_INPUT_APPEND_RE.match(path)
        if match and method == "POST":
            data = handler._read_json()
            result = chief.append_realtime_input(match.group(1), data)
            handler._send_json(200, result)
            return True
        match = RT_CLOSE_RE.match(path)
        if match and method == "POST":
            data = handler._read_json()
            handler._send_json(200, {"session": chief.close_realtime_session(match.group(1), str(data.get("reason") or "user_stop"))})
            return True
        match = TRIAL_ACTION_RE.match(path)
        if match:
            trial_id, action = match.group(1), match.group(2)
            if method == "DELETE" or (method == "POST" and action == "eliminate"):
                handler._read_json()
                handler._send_json(200, chief.eliminate_trial(trial_id))
                return True
            if method == "POST" and action == "adopt":
                handler._read_json()
                handler._send_json(200, chief.adopt_trial(trial_id))
                return True
            raise ValueError("试聘操作不支持")
        match = APPROVAL_ACTION_RE.match(path)
        if match:
            data = handler._read_json()
            approval_id, action = match.group(1), match.group(2)
            result = chief.approve_approval(approval_id) if action == "approve" else chief.reject_approval(approval_id, str(data.get("reason") or ""))
            handler._send_json(200, {"task": result})
            return True
        match = TASK_CANCEL_RE.match(path)
        if match:
            handler._read_json()
            handler._send_json(200, {"task": chief.cancel_task(match.group(1))})
            return True
        if path == "/api/chief/agents" and method == "POST":
            data = handler._read_json()
            handler._send_json(201, {"agent": chief.register_agent(str(data.get("card_url") or ""))})
            return True
        match = GRANT_REVOKE_RE.match(path)
        if match:
            handler._read_json()
            handler._send_json(200, chief.revoke_grant(match.group(1)))
            return True
        match = JOB_RESPOND_RE.match(path)
        if match:
            data = handler._read_json()
            handler._send_json(200, {"job": chief.respond_job(match.group(1), str(data.get("answer") or ""))})
            return True
        if path == "/api/chief/memory/consolidate":
            handler._read_json()
            handler._send_json(200, chief.consolidate_memory())
            return True
        if method == "POST" and path == "/api/chief/proactive/evaluate":
            data = handler._read_json()
            handler._send_json(200, chief.proactive_evaluate(data))
            return True
        if method == "POST" and path == "/api/chief/proactive/run":
            data = handler._read_json()
            handler._send_json(200, chief.proactive_run(data))
            return True
        if method == "POST" and path.startswith("/api/chief/proactive/live/"):
            rest = path[len("/api/chief/proactive/live/"):]
            data = handler._read_json()
            if rest.endswith("/start"):
                handler._send_json(200, chief.start_proactive_live(rest[:-len("/start")], data))
                return True
            if rest.endswith("/stop"):
                handler._send_json(200, chief.stop_proactive_live(rest[:-len("/stop")], data))
                return True
            if rest.endswith("/evaluate"):
                handler._send_json(200, chief.proactive_live_evaluate(rest[:-len("/evaluate")], data))
                return True
            if rest.endswith("/cue"):
                handler._send_json(200, chief.proactive_live_cue(rest[:-len("/cue")], data))
                return True
            raise KeyError("接口不存在")
        if path == "/api/chief/memory/search":
            data = handler._read_json()
            query_text = data.get("query")
            if not isinstance(query_text, str):
                raise ValueError("query 必须是字符串")
            handler._send_json(200, chief.search_memory(query_text, top_k=data.get("top_k"), type_=data.get("type")))
            return True
        if path == "/api/chief/system/probe":
            handler._read_json()
            embedder = chief.memory.embedder
            try:
                vectors = embedder.embed_batch(["连接检查：幕僚长期记忆检索"])
                handler._send_json(200, {"ok": True, "embedding": {"ok": True, "dimension": len(vectors[0]) if vectors else 0,
                                                                  "mode": getattr(embedder, "mode", ""),
                                                                  "model": getattr(embedder, "model", "")}})
            except Exception as exc:  # noqa: BLE001
                handler._send_json(200, {"ok": False, "embedding": {"ok": False, "error": str(exc)[:400]}})
            return True
        handler._safe_error(404, "接口不存在", "not_found")
        return True
    except PersonaValidationError as exc:
        try:
            handler._send_json(400, {"error": {"code": "persona_invalid", "message": str(exc), "errors": exc.errors}})
        except Exception:  # noqa: BLE001
            pass
        return True
    except KeyError as exc:
        handler._safe_error(404, str(exc.args[0] if exc.args else "资源不存在"), "not_found")
        return True
    except ValueError as exc:
        handler._safe_error(400, str(exc), "bad_request")
        return True
    except MemoryBackendError as exc:
        handler._safe_error(503, str(exc), "memory_backend_unavailable")
        return True
    except ModelBusy as exc:
        handler._safe_error(409, str(exc), "model_busy")
        return True
    except RuntimeError as exc:
        handler._safe_error(502, str(exc), "upstream_error")
        return True
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        handler._safe_error(500, f"{type(exc).__name__}: {exc}", "internal_error")
        return True
