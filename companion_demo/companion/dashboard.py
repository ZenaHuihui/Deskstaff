"""Map the React dashboard's data model to Chief's single-user SQLite store."""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from .hackson_model import check_profile
from .adaptation import SENSITIVE, extract_fact, initialize, observe, signals, snapshot
from .call_asr import transcribe

LAYERS = {"semantic": "semantic", "episodic": "episodic", "persona": "procedural"}
STAGES = {"draft", "active", "blocked", "done"}


def vector(traits):
    if not isinstance(traits, dict) or "emotionalStability" not in traits or len(traits) != 5:
        raise ValueError("需要完整的五维评分")
    if any(type(x) not in (float, int) or not 0 <= x <= 100 for x in traits.values()):
        raise ValueError("人格评分范围为 0 到 100")
    return check_profile({("emotional_stability" if k == "emotionalStability" else k): v / 100
                          for k, v in traits.items()})


def _read(chief, key, default):
    return json.loads(chief._meta_get("dashboard." + key, json.dumps(default)))


def _write(chief, key, value):
    chief._meta_set("dashboard." + key, json.dumps(value, ensure_ascii=False, allow_nan=False))
    return {"ok": True}


def restore_workspace(chief):
    with chief.lock:
        state = _profile(chief)
        if state.get("onboarded") and state.get("staff_id") in chief.workspace_defaults:
            _sync_role(chief, state)
            if not chief._meta_get("dashboard.policy"):
                _write(chief, "policy", "ask")


def _sync_role(chief, state):
    staff = state.get("staff_id")
    if staff in chief.workspace_defaults and state.get("onboarded"):
        chief.realtime_adapter.profiles[staff] = vector(state["traits_vector"])
        if chief.get_active_persona_id() != staff:
            chief.set_active_persona(staff)


def save_profile(chief, state):
    old = _read(chief, "state", {})
    _write(chief, "state", state)
    if old.get("version") != state.get("version"):
        _sync_role(chief, state)
        chief._emit("dashboard.profile", snapshot(state))


def resolve_chat(chief, event, options):
    """Guard against a stale browser sending an earlier hire's vector."""
    if event is None or options.get("session_id") not in (None, "main"):
        return
    if not isinstance(event, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(event.get("event_id") or "")):
        raise ValueError("互动事件无效")
    with chief.lock:
        state = _current(chief, event)
        _sync_role(chief, state)
        options["personality"] = vector(state["traits_vector"])
        options["workspace_staff"] = state["staff_id"]


def identity(chief, persona_id):
    if persona_id not in chief.workspace_defaults:
        return ""
    role = chief.persona_registry.get(persona_id)
    name = (_read(chief, "state", {}).get("preferences") or {}).get("callName")
    text = f"当前助理姓名为{role.name}。"
    if isinstance(name, str) and name != "你" and re.fullmatch(r"[A-Za-z0-9_·\u4e00-\u9fff ]{1,24}", name):
        text += f"用户希望被称为{name}。"
    return text


def _memory(m):
    return dict(id=str(m["id"]), layer="persona" if m["type"] == "procedural" else m["type"],
                content=m["content"], source=m["source"], confidence=m["confidence"],
                lastHit=m.get("last_accessed_at") or "尚未命中", updatedAt=m["updated_at"],
                muted=m["status"] != "active", cosine=m.get("cosine"))


def _managed_task(chief, method, task_id, body):
    with chief.lock:
        task = chief.get_task(task_id)
        if task["session_id"] != "main":
            raise KeyError("任务不属于主会话")
        if method == "POST":
            action = body.get("action")
            if action in ("approve", "reject"):
                approval = next((a for a in task["approvals"] if a["id"] == body.get("approval_id")
                                 and a["state"] == "pending"), None)
                if task["state"] != "AWAITING_APPROVAL" or not approval:
                    raise ValueError("审批已过期或不属于此任务")
                if action == "approve":
                    if _read(chief, "policy", "ask") == "deny":
                        raise ValueError("工作台已禁止外派")
                    chief.approve_approval(approval["id"])
                else:
                    chief.reject_approval(approval["id"])
            elif action == "cancel":
                chief.cancel_task(task_id)
            elif action == "respond":
                job = next((j for j in task["jobs"] if j["state"] == "NEEDS_INPUT"
                            and j["id"] == body.get("job_id")), None)
                if task["state"] != "WAITING_USER" or not job:
                    raise ValueError("没有待补充的内容")
                chief.respond_job(job["id"], body.get("answer", ""))
            else:
                raise ValueError("不支持的任务操作")
            task = chief.get_task(task_id)
        elif method != "GET":
            raise ValueError("不支持的任务操作")
    approval = next((a for a in task["approvals"] if a["state"] == "pending"), None)
    job = next((j for j in task["jobs"] if j["state"] == "NEEDS_INPUT"), None)
    return dict(id=task_id, state=task["state"], result=task["result_text"], error=task["error"],
                steps=[dict(title=s["title"], state=s["state"], inference=s["output"].get("inference"))
                       for s in task["steps"]],
                approval=dict(id=approval["id"], agent=approval["agent_name"],
                              payload=approval["payload_preview"].get("payload")) if approval else None,
                job=dict(id=job["id"], question=job["progress_message"]) if job else None)


def _board(chief, method, path, body, query):
    with chief.lock:
        items = _read(chief, "board", [])
        if method == "GET":
            for task in chief.list_tasks(100):
                state = task["state"]
                stage = ("done" if state == "COMPLETED" else "active" if state in
                         {"RUNNING", "PLANNING", "QUEUED", "VERIFYING", "WAITING_EXTERNAL", "ACCEPTED"} else "blocked")
                reason = {"AWAITING_APPROVAL": "等待审核外派内容", "WAITING_USER": "等待补充信息",
                          "CANCELED": "任务已取消", "GATE_DENIED": "已拒绝外派"}.get(state)
                items.append(dict(blockedReason=task.get("error") or reason, state=state, id=task["id"], title=task["title"], status=stage, priority="normal",
                                  step=(task.get("result_preview") or task.get("error") or state)[:200],
                                  updatedAt=task["updated_at"], managed=True, planner=task["planner_source"]))
            status = query.get("status", [""])[0]
            return {"items": [t for t in items if not status or t["status"] == status]}
        if method == "POST" and path == "/tasks":
            title = str(body.get("title", "")).strip()[:300]
            if not title or body.get("status") not in STAGES:
                raise ValueError("请填写任务及有效状态")
            item = dict(id=uuid.uuid4().hex, title=title, status=body["status"],
                        priority="normal", step=str(body.get("step", ""))[:400])
            items.insert(0, item)
        else:
            item = next((t for t in items if t["id"] == path.rsplit("/", 1)[-1]), None)
            if not item:
                raise KeyError("找不到手动任务，模型任务请在幕僚控制台管理")
            if method == "DELETE":
                items.remove(item)
                return _write(chief, "board", items)
            if method != "PATCH":
                raise ValueError("不支持的任务操作")
            new = body.get("status")
            allowed = {"draft": "active", "active": "blocked", "blocked": "active"}
            if new not in STAGES or new not in (item["status"], "done", allowed.get(item["status"])):
                raise ValueError("不允许的任务状态变更")
            reason = str(body.get("blockedReason") or "").strip()
            if new == "blocked" and not reason:
                raise ValueError("请填写阻塞原因")
            if new == "done" and item["status"] != "done":
                state = _profile(chief)
                if state.get("onboarded") and state.get("learning"):
                    observe(state, "done_" + item["id"], "complete", "")
                    save_profile(chief, state)
            item.update(status=new, blockedReason=reason if new == "blocked" else "")
        item["updatedAt"] = datetime.now().isoformat(timespec="seconds")
        _write(chief, "board", items)
        return {"ok": True, "item": item, "profile": snapshot(_profile(chief))}


def _profile(chief):
    state = _read(chief, "state", {})
    if state.get("staff_id") and not state.get("generation"):
        initialize(state, state["traits_vector"])
        _write(chief, "state", state)
    return state


def _current(chief, body):
    state = _profile(chief)
    if not state.get("onboarded") or state.get("generation") != body.get("generation"):
        raise ValueError("角色或手动配置已变化，请刷新")
    return state


def _write_fact(chief, fact, source="实时通话"):
    key = chief.store._make_key("semantic", fact)
    with chief.store.lock:
        exists = chief.store.conn.execute(
            "SELECT id FROM memories WHERE type='semantic' AND (key=? OR content=?)", (key, fact)
        ).fetchone()
    if exists:
        return None
    item = chief.store.create_memory(dict(type="semantic", content=fact, key=key),
                                     session_id="main", source=source, reason="用户陈述的长期偏好或事实")
    chief._emit("memory.consolidated", {"applied_count": 1})
    return str(item["id"])


# Bound the number of simultaneous searches. Never queue old queries behind a
# slow network link or put their answers into a later audio turn.
_SEARCH = ThreadPoolExecutor(max_workers=1, thread_name_prefix="call-recall")
_AVAILABLE = threading.BoundedSemaphore()


def _safe_hit(m):
    return (m["type"] in ("semantic", "episodic") and not signals(m["content"])
            and not SENSITIVE.search(m["content"]))


def _local_matches(chief, text):
    # The memory store may hold its own lock during a remote embedding request.
    # Chief's second SQLite connection can still read the last committed state.
    def grams(value):
        words = re.findall(r"[\u4e00-\u9fff]+|[a-z0-9]+", value.lower())
        return {w[i:i+2] for w in words for i in range(len(w)-1)} - {
            "我喜", "喜欢", "什么", "知道", "可以", "请问", "记住", "记得", "每天", "我的", "名字"}
    query = grams(text)
    with chief.lock:
        rows = chief.conn.execute(
            "SELECT id,type,content FROM memories WHERE status='active' ORDER BY updated_at DESC LIMIT 200"
        ).fetchall()
    matches = [(len(query & grams(row["content"])), row) for row in rows if _safe_hit(row)]
    matches.sort(key=lambda item: item[0], reverse=True)
    return [row for score, row in matches[:1] if score >= 2]


def _recall(chief, text):
    method = "local"
    hits = None
    if _AVAILABLE.acquire(blocking=False):
        future = _SEARCH.submit(chief.memory.retrieve, text, top_k=4, record_access=False)
        future.add_done_callback(lambda _: _AVAILABLE.release())
        try:
            hits = future.result(timeout=0.65)
            method = "qwen"
        except Exception:
            # The caller will mark the fallback in the response.
            pass
    if hits is None:
        hits = _local_matches(chief, text)
    return method, [dict(id=str(m["id"]), content=m["content"][:160]) for m in hits if _safe_hit(m)][:2]


def interact(chief, body):
    kind = body.get("kind")
    event_id = body.get("event_id")
    if kind not in ("voice", "supplement", "chat", "interrupt", "complete"):
        raise ValueError("不支持的互动类型")
    if not isinstance(event_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", event_id):
        raise ValueError("缺少有效事件 ID")
    with chief.lock:
        state = _current(chief, body)
        if not (state["learning"] or state["call_memory"]) or event_id in state["seen"]:
            return {"ok": True, "profile": snapshot(state)}
    text = body.get("text", "")
    if kind == "voice":
        try:
            text = transcribe(body.get("pcm"), body.get("codec", "pcm16"))
        except (ImportError, RuntimeError) as exc:
            raise ValueError("本地语音转写不可用，请检查 SenseVoice 安装") from exc
    if not isinstance(text, str) or len(text) > (4000 if kind == "chat" else 512):
        raise ValueError("互动内容过长")
    text = text.strip()
    with chief.lock:
        state = _current(chief, body)
        if not observe(state, event_id, kind, text):
            return {"ok": True, "profile": snapshot(state)}
        save_profile(chief, state)
    out = {"ok": True, "profile": snapshot(state), "hits": []}
    if not text or kind not in ("voice", "supplement") or SENSITIVE.search(text):
        return out
    if kind == "voice":
        out["transcript"] = text
    if not state["call_memory"]:
        return out
    fact = extract_fact(text)
    try:
        if fact:
            out["saved"] = _write_fact(chief, fact)
        elif not signals(text):
            out["retrieval"], out["hits"] = _recall(chief, text)
    except Exception:
        out["warning"] = "本次记忆写入失败" if fact else "本次记忆检索失败"
    return out


def record_chat(chief, event, message):
    # A stale in-flight chat must never override a manual edit or a different hire.
    if not isinstance(event, dict):
        return {}
    try:
        result = {"profile": interact(chief, {**event, "kind": "chat", "text": message})["profile"]}
        if re.match(r"^(?:请你?|帮我|请帮我)?记住", message.strip()):
            fact = extract_fact(message)
            if fact:
                try:
                    result["remembered"] = "created" if _write_fact(chief, fact, "文字会话") else "exists"
                except Exception:
                    result["memory_warning"] = "本次记忆写入失败"
            else:
                result["remembered"] = "skipped"
        return result
    except ValueError:
        return {}


def _proactive(chief, body):
    """Prepare a single invitation. Only a still-idle tab can commit the reply."""
    with chief.lock:
        state = _current(chief, body)
        preferences = state.get("preferences") or {}
        quiet = {"ok": True, "skipped": True}
        if preferences.get("proactiveEnabled") is False:
            return quiet
        now = time.monotonic()
        last = (chief.list_messages("main", limit=1) or [{}])[-1]
        if last.get("meta", {}).get("channel") == "proactive":
            return quiet
        key = (state["generation"], state["version"], last.get("id"))
        if "ticket" in body:
            draft = getattr(chief, "_idle_draft", None)
            if not draft or draft["ticket"] != body["ticket"] or draft["key"] != key or now > draft["expires"]:
                return quiet
            chief._idle_draft = None
            chief._add_message("main", "assistant", draft["reply"], state["staff_id"], meta={"channel":"proactive"})
            return {"ok": True, "reply": draft["reply"], "inference": draft["inference"]}
        delay = preferences.get("proactiveSeconds", 90)
        if delay not in (15, 30, 60, 90, 180, 300):
            delay = 90
        if getattr(chief, "_idle_generating", False) or now < getattr(chief, "_idle_next", 0):
            return quiet
        chief._idle_generating = True
        chief._idle_next = now + delay
        chief._idle_draft = None
        session = chief._get_session("main")
    try:
        instruction = ("现在由你主动开启交流。结合最近的对话，用一句简短自然的中文发起一个新话题或关心一下对方。"
                       "没有上下文时可以分享一个生活小趣闻。不要催促、责问、假装感知用户状态或复述指令。只输出要说的话。")
        reply, info = chief._generate_chat(session, state["staff_id"], instruction, [],
                                           personality=vector(state["traits_vector"]))
        ticket = uuid.uuid4().hex
        with chief.lock:
            chief._idle_draft = dict(ticket=ticket, key=key, expires=time.monotonic()+20, reply=reply, inference=info)
        return {"ok": True, "ticket": ticket}
    finally:
        with chief.lock:
            chief._idle_generating = False


def handle(chief, method, path, query, body):
    if method == "GET" and path == "/state":
        with chief.lock:
            state = _profile(chief)
            return {**{k: v for k, v in state.items() if k not in ("seen", "counters")},
                    "onboarded": bool(state.get("onboarded"))}
    if path == "/proactive" and method == "POST":
        return _proactive(chief, body)
    if path == "/interaction" and method == "POST":
        return interact(chief, body)
    if path == "/adaptation" and method == "PATCH":
        with chief.lock:
            state = _current(chief, body)
            for key in ("learning", "call_memory"):
                if key in body:
                    if type(body[key]) is not bool:
                        raise ValueError("开关参数应为布尔值")
                    state[key] = body[key]
            state["generation"] = uuid.uuid4().hex
            state["version"] += 1
            state["counters"] = {}
            save_profile(chief, state)
            return {"ok": True, "profile": snapshot(state)}
    if method == "POST" and path == "/state/reset":
        with chief.lock:
            if chief.get_active_persona_id() in chief.workspace_defaults:
                chief.set_active_persona(chief.realtime_adapter.default_id)
            previous = _profile(chief)
            _write(chief, "state", {"onboarded": False, "learning":previous.get("learning", True),
                                     "call_memory": previous.get("call_memory", True)})
            chief._emit("dashboard.reset", {})
            return {"ok": True}
    if method == "PATCH" and path == "/preferences":
        if "proactiveEnabled" in body and type(body["proactiveEnabled"]) is not bool:
            raise ValueError("主动对话开关需要布尔值")
        if "proactiveSeconds" in body and body["proactiveSeconds"] not in (15, 30, 60, 90, 180, 300):
            raise ValueError("请选择有效的主动对话间隔")
        with chief.lock:
            state = _read(chief, "state", {})
            state["preferences"] = {**(state.get("preferences") or {}), **body}
            return _write(chief, "state", state)
    match = re.fullmatch(r"/personas/([a-zA-Z0-9_-]{1,80})/(hire|reject|traits)", path)
    if match:
        staff, action = match.groups()
        if action == "reject" and method == "POST":
            return {"ok": True}  # Interviews are stateless.
        traits = body.get("traits_vector")
        vector(traits)
        with chief.lock:
            if action == "hire" and method == "POST":
                if body.get("preferences") is not None and not isinstance(body["preferences"], dict):
                    raise ValueError("请提供有效偏好设置")
                previous = _read(chief, "state", {})
                if not chief._meta_get("dashboard.policy"):
                    _write(chief, "policy", "ask")
                state = dict(staff_id=staff, onboarded=bool(body.get("preferences")),
                             learning=previous.get("learning", True), call_memory=previous.get("call_memory", True),
                             preferences=body.get("preferences"), name=str(body.get("name", ""))[:40],
                             brief=body.get("hiring_brief"))
            elif action == "traits" and method == "PATCH":
                state = _read(chief, "state", {})
                if staff != state.get("staff_id") or body.get("generation", state.get("generation")) != state.get("generation"):
                    raise ValueError("当前角色已变更，请刷新")
            else:
                raise ValueError("不支持的人格操作")
            if staff in chief.workspace_defaults:
                state["name"] = chief.persona_registry.get(staff).name
            initialize(state, traits)
            save_profile(chief, state)
            return {"ok": True, "staff_id": staff, "profile": snapshot(state)}
    if path == "/interview" and method == "POST":
        question = str(body.get("message", "")).strip()
        if not question or len(question) > 1000:
            raise ValueError("请填写面试问题，最多 1000 字")
        profile = vector(body.get("traits_vector"))
        ctx = {"chief_role": "chat", "personality": profile, "user_message": question}
        staff = body.get("staff_id")
        intro = identity(chief, staff) if isinstance(staff, str) and staff in chief.workspace_defaults else ""
        messages = [{"role":"system","content":intro + "你正在参加桌面助理面试。用两三句话回答面试官，不要编造已经完成的操作。"},
                    {"role":"user","content":question}]
        reply = chief._stream_text(chief.realtime_adapter, messages, ctx)
        return {"ok": True, "reply": reply, "inference": ctx.get("inference")}
    if path == "/sessions/latest" and method == "GET":
        messages = chief.list_messages("main", limit=200)
        return {"messages": [dict(id=str(m["id"]), role=m["role"], content=m["content"],
                                  timestamp=m["ts"][11:16], where="local",
                                  source="memory" if m["meta"].get("memory_ids") else "local")
                             for m in messages]}
    if path == "/metrics/inference" and method == "GET":
        from .inference_metrics import read_metrics
        return read_metrics(chief.realtime_adapter)
    if path == "/metrics/today" and method == "GET":
        today = datetime.now().date().isoformat()
        return {"memory_added_today": sum(m["created_at"].startswith(today) for m in chief.store.get_memories())}
    if path == "/memory" and method == "GET":
        q = query.get("q", [""])[0].strip()
        layer = LAYERS.get(query.get("layer", [""])[0])
        rows = (chief.search_memory(q, top_k=30, type_=layer)["hits"] if q else
                chief.store.get_memories(type_=layer, include_archived=True))
        return {"items": [_memory(m) for m in rows]}
    if path == "/memory" and method == "POST":
        layer = LAYERS.get(body.get("layer"))
        if not layer:
            raise ValueError("无效的记忆类别")
        item = chief.store.create_memory({"type": layer, "content": body.get("content")},
                                         source=str(body.get("source") or "手动新增")[:80])
        return {"ok": True, "item": _memory(item)}
    target = re.fullmatch(r"/memory/(\d+)", path)
    if target:
        mid = int(target.group(1))
        store = chief.store
        if method == "DELETE":
            store.delete_memory(mid)
            return {"ok": True}
        if method == "PATCH":
            if "muted" in body and type(body["muted"]) is not bool:
                raise ValueError("muted 应为布尔值")
            if "content" in body:
                store.update_memory(mid, {"content": body["content"]})
            if "muted" in body:
                with store.lock:
                    store.conn.execute("UPDATE memories SET status=? WHERE id=?",
                                       ("archived" if body["muted"] else "active", mid))
                    store.conn.commit()
            item = store.get_memory(mid)
            if not item:
                raise KeyError("记忆不存在")
            return {"ok": True, "item": _memory(item)}
    managed = re.fullmatch(r"/managed/([A-Za-z0-9_-]+)", path)
    if managed:
        return _managed_task(chief, method, managed[1], body)
    if path == "/tasks" or path.startswith("/tasks/"):
        return _board(chief, method, path, body, query)
    if path == "/policy":
        if method == "GET":
            return {"network_policy": _read(chief, "policy", "ask")}
        if method == "PATCH" and body.get("network_policy") in ("ask", "allow", "deny"):
            return _write(chief, "policy", body["network_policy"])
        raise ValueError("未知联网策略")
    if path.startswith("/privacy/audit") and method == "GET":
        rows = chief.list_egress_audits(100)
        audits = [dict(id=str(a["id"]), time=a.get("ts", ""), task=a.get("task_id", ""),
                       chars=a.get("byte_size", 0), target=a.get("agent_id", ""),
                       entitiesCount=len(a["redaction_hits"]), status="blocked" if a["decision"] != "allow" else ("masked" if a["redaction_hits"] else "allowed"),
                       originalText="审计记录不保留原文", maskedText=a.get("reason", ""), mappings=[])
                  for a in rows]
        if path == "/privacy/audit":
            return {"items": audits}
        return next((a for a in audits if a["id"] == path.split("/")[3]), {})
    raise KeyError("未知工作台接口")
