"""Map the React dashboard's data model to Chief's single-user SQLite store."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime

from .hackson_model import check_profile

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


def _memory(m):
    return dict(id=str(m["id"]), layer="persona" if m["type"] == "procedural" else m["type"],
                content=m["content"], source=m["source"], confidence=m["confidence"],
                lastHit=m.get("last_accessed_at") or "尚未命中", updatedAt=m["updated_at"],
                muted=m["status"] != "active", cosine=m.get("cosine"))


def _board(chief, method, path, body, query):
    with chief.lock:
        items = _read(chief, "board", [])
        if method == "GET":
            for task in chief.list_tasks(100):
                state = task["state"]
                stage = ("done" if state == "COMPLETED" else "active" if state in
                         {"RUNNING", "PLANNING", "QUEUED", "VERIFYING", "WAITING_EXTERNAL", "ACCEPTED"} else "blocked")
                items.append(dict(id=task["id"], title=task["title"], status=stage, priority="normal",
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
            item.update(status=new, blockedReason=reason if new == "blocked" else "")
        item["updatedAt"] = datetime.now().isoformat(timespec="seconds")
        _write(chief, "board", items)
        return {"ok": True, "item": item}


def handle(chief, method, path, query, body):
    if method == "GET" and path == "/state":
        return _read(chief, "state", {"onboarded": False})
    if method == "POST" and path == "/state/reset":
        return _write(chief, "state", {"onboarded": False})
    if method == "PATCH" and path == "/preferences":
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
                state = dict(staff_id=staff, onboarded=bool(body.get("preferences")),
                             preferences=body.get("preferences"), name=str(body.get("name", ""))[:40],
                             brief=body.get("hiring_brief"))
            elif action == "traits" and method == "PATCH":
                state = _read(chief, "state", {})
                if staff != state.get("staff_id"):
                    raise ValueError("当前角色已变更，请刷新")
            else:
                raise ValueError("不支持的人格操作")
            state["traits_vector"] = traits
            _write(chief, "state", state)
            return {"ok": True, "staff_id": staff}
    if path == "/interview" and method == "POST":
        question = str(body.get("message", "")).strip()
        if not question or len(question) > 1000:
            raise ValueError("请填写面试问题，最多 1000 字")
        profile = vector(body.get("traits_vector"))
        ctx = {"chief_role": "chat", "personality": profile, "user_message": question}
        messages = [{"role":"system","content":"你正在参加桌面助理面试。用两三句话回答面试官，不要编造已经完成的操作。"},
                    {"role":"user","content":question}]
        reply = chief._stream_text(chief.realtime_adapter, messages, ctx)
        return {"ok": True, "reply": reply, "inference": ctx.get("inference")}
    if path == "/sessions/latest" and method == "GET":
        messages = chief.list_messages("main", limit=200)
        return {"messages": [dict(id=str(m["id"]), role=m["role"], content=m["content"],
                                  timestamp=m["ts"][11:16], where="local",
                                  source="memory" if m["meta"].get("memory_ids") else "local")
                             for m in messages]}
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
