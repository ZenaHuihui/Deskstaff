"""Task planning, approvals, cancellation and read models for the Chief demo."""
from __future__ import annotations

import json
import re
import threading
import time
import uuid

from .a2a import A2AClient, A2AError, build_message, scan_and_redact, sha256_hex
from .chief_a2a import _future_iso, _is_past
from .chief_base import CAPABILITIES, _new_id, now_iso
from .personas import get_persona

FINAL_TASK_STATES = {"COMPLETED", "FAILED", "CANCELED", "EXPIRED", "GATE_DENIED"}
_ALLOWED_PLAN_CAPS = {"local.summarize", "local.commit", "local.organize", "external.research"}
_RESEARCH_RE = re.compile(r"查一下|查查|调研|检索|搜索|竞品|公开资料|公开信息|对比表|research", re.I)


class _TaskCanceled(Exception):
    pass


def parse_json_object(raw: str) -> dict:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("响应不是合法 JSON")
        data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("JSON 必须是对象")
    return data


def _status_text(status_message) -> str:
    if isinstance(status_message, str):
        return status_message.strip()
    if not isinstance(status_message, dict):
        return ""
    parts = status_message.get("parts") if isinstance(status_message.get("parts"), list) else []
    texts = [str(p.get("text")) for p in parts if isinstance(p, dict) and p.get("text")]
    return " ".join(t.strip() for t in texts if t.strip())


class ChiefTaskMixin:
    # ---------------------------------------------------------------- plans
    @staticmethod
    def _fallback_plan(message: str, research: bool) -> list[dict]:
        if research:
            return [
                {"step_key": "s1", "title": "外派 Research Agent 检索公开资料", "kind": "external_agent",
                 "capability": "external.research",
                 "arguments": {"skill_id": "public-research", "query": message[:300]}},
                {"step_key": "s2", "title": "本地整理并交叉核对", "kind": "model_only",
                 "capability": "local.summarize", "arguments": {}},
                {"step_key": "s3", "title": "写入工作区产物", "kind": "local_tool",
                 "capability": "local.commit", "arguments": {}},
            ]
        return [
            {"step_key": "s1", "title": "本地整理成稿", "kind": "model_only",
             "capability": "local.summarize", "arguments": {}},
            {"step_key": "s2", "title": "写入工作区产物", "kind": "local_tool",
             "capability": "local.commit", "arguments": {}},
        ]

    def _normalize_plan(self, steps, message: str, allowed_caps: set[str]) -> list[dict] | None:
        if not isinstance(steps, list) or not steps:
            return None
        parsed: list[dict] = []
        for item in steps[: int(self.chief_cfg.get("max_steps", 12))]:
            if not isinstance(item, dict):
                continue
            cap = str(item.get("capability") or "").strip()
            if cap not in CAPABILITIES or cap not in allowed_caps or cap not in _ALLOWED_PLAN_CAPS:
                continue
            args = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
            args = dict(args)
            if cap == "external.research":
                args["skill_id"] = str(args.get("skill_id") or "public-research")
                args["query"] = str(args.get("query") or message)[:600]
            parsed.append({
                "title": str(item.get("title") or CAPABILITIES[cap]["title"])[:80],
                "kind": CAPABILITIES[cap]["kind"],
                "capability": cap,
                "arguments": args,
            })
        if not parsed:
            return None
        ext = next((s for s in parsed if s["capability"] == "external.research"), None)
        summarize = next((s for s in parsed if s["capability"] == "local.summarize"), None)
        commit = next((s for s in parsed if s["capability"] == "local.commit"), None)
        if ext is None:
            summarize = summarize or {"title": "本地整理成稿", "kind": "model_only",
                                      "capability": "local.summarize", "arguments": {}}
            commit = commit or {"title": "写入工作区产物", "kind": "local_tool",
                                "capability": "local.commit", "arguments": {}}
            ordered = [summarize, commit]
        else:
            summarize = summarize or {"title": "本地整理并交叉核对", "kind": "model_only",
                                      "capability": "local.summarize", "arguments": {}}
            commit = commit or {"title": "写入工作区产物", "kind": "local_tool",
                                "capability": "local.commit", "arguments": {}}
            ordered = [ext, summarize, commit]
        out = []
        for index, step in enumerate(ordered, start=1):
            out.append({**step, "step_key": f"s{index}"})
        return out

    def _plan_system_prompt(self, allowed_caps: list[str]) -> str:
        if self.persona_engine.engine_name == "vector":
            # Keep the complete plan within the short-generation limit of the N1X API.
            return (
                '负责规划工作步骤。只输出一个 JSON 对象，不加说明。'
                '本地任务输出 {"steps":[{"capability":"local.summarize"},{"capability":"local.commit"}]}。'
                '仅当需要外部调研且权限允许时，在 steps 开头增加 {"capability":"external.research"}。'
                '允许使用的能力为 ' + ", ".join(allowed_caps)
            )
        caps = "\n".join(
            f"- {c}: {CAPABILITIES[c]['title']}（{CAPABILITIES[c]['level']}）" for c in allowed_caps if c in CAPABILITIES
        )
        return (
            "你是幕僚的任务规划器。把用户目标拆成少量步骤，只输出一个 JSON 对象，不要解释或 Markdown：\n"
            '{"steps":[{"id":"s1","title":"步骤名","kind":"external_agent|model_only|local_tool",'
            '"capability":"能力ID","arguments":{},"success_check":"可验收的完成标准"}]}\n\n'
            "可用能力（只能从中选）：\n"
            f"{caps}\n\n"
            "规则：\n"
            "1. 如果任务需要外部公开资料调研，先放 external.research，再放 local.summarize，最后 local.commit；\n"
            "2. 纯本地任务只放 local.summarize + local.commit；\n"
            "3. 不要使用未列出的能力，不要添加外部发送/支付/删除步骤；最多 6 步。"
        )

    def _plan_task(self, message: str, persona_id: str) -> tuple[list[dict], str]:
        card = get_persona(persona_id)
        allowed = [c for c in card.tool_allowlist if c in _ALLOWED_PLAN_CAPS]
        if "local.summarize" not in allowed:
            allowed.append("local.summarize")
        if "local.commit" not in allowed:
            allowed.append("local.commit")
        research_hint = bool(_RESEARCH_RE.search(message))
        try:
            prompt = self._plan_system_prompt(allowed)
            messages = [{"role": "system", "content": prompt}, {"role": "user", "content": message}]
            context = {"chief_role": "plan", "user_message": message, "persona_id": persona_id}
            raw = self._stream_text(self.realtime_adapter, messages, context)
            data = parse_json_object(raw)
            steps = self._normalize_plan(data.get("steps"), message, set(allowed))
            if steps:
                has_ext = any(s["capability"] == "external.research" for s in steps)
                if has_ext == research_hint or research_hint:
                    return steps, "model"
        except Exception:  # noqa: BLE001 - deterministic fallback keeps tasks usable when planner JSON fails
            pass
        return self._fallback_plan(message, research_hint), "fallback"

    # ------------------------------------------------------------ task read
    def _task_row(self, task_id: str) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise KeyError("任务不存在")
        return dict(row)

    def _step_rows(self, task_id: str) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM chief_steps WHERE task_id=? ORDER BY idx ASC", (task_id,)).fetchall()
        return [dict(row) for row in rows]

    def _step_row(self, step_id: int) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_steps WHERE id=?", (step_id,)).fetchone()
        if not row:
            raise KeyError("任务步骤不存在")
        return dict(row)

    def _approval_public(self, row) -> dict:
        item = dict(row) if not isinstance(row, dict) else dict(row)
        try:
            item["payload_preview"] = json.loads(item.pop("payload_preview_json", "{}") or "{}")
        except json.JSONDecodeError:
            item["payload_preview"] = {}
        item["payload_sha256_short"] = (item.get("payload_sha256") or "")[:16]
        try:
            agent = self.conn.execute("SELECT name FROM chief_agents WHERE id=?", (item.get("agent_id", ""),)).fetchone()
            item["agent_name"] = agent["name"] if agent else item.get("agent_id", "")
        except Exception:  # noqa: BLE001
            item["agent_name"] = item.get("agent_id", "")
        return item

    def _approval_row(self, approval_id: str) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_approvals WHERE id=?", (approval_id,)).fetchone()
        if not row:
            raise KeyError("审批不存在")
        return dict(row)

    def list_approvals(self, state: str | None = None) -> list[dict]:
        with self.lock:
            if state:
                rows = self.conn.execute("SELECT * FROM chief_approvals WHERE state=? ORDER BY created_at DESC", (state,)).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM chief_approvals ORDER BY created_at DESC LIMIT 100").fetchall()
        return [self._approval_public(row) for row in rows]

    def get_approval(self, approval_id: str) -> dict:
        return self._approval_public(self._approval_row(approval_id))

    def get_task(self, task_id: str) -> dict:
        task = self._task_row(task_id)
        steps = self._step_rows(task_id)
        with self.lock:
            approvals = self.conn.execute("SELECT * FROM chief_approvals WHERE task_id=? ORDER BY created_at ASC", (task_id,)).fetchall()
            jobs = self.conn.execute("SELECT * FROM chief_jobs WHERE task_id=? ORDER BY created_at ASC", (task_id,)).fetchall()
        artifacts = self.list_artifacts(task_id=task_id, limit=20)
        public_steps = []
        for step in steps:
            try:
                args = json.loads(step.get("args_json") or "{}")
            except json.JSONDecodeError:
                args = {}
            try:
                output = json.loads(step.get("output_json") or "{}")
            except json.JSONDecodeError:
                output = {}
            public_steps.append({
                "id": step["id"], "idx": step["idx"], "step_key": step["step_key"], "title": step["title"],
                "kind": step["kind"], "capability": step["capability"], "args": args, "state": step["state"],
                "output": output, "error": step.get("error") or "", "started_at": step.get("started_at"),
                "finished_at": step.get("finished_at"),
            })
        try:
            plan = json.loads(task.get("plan_json") or "{}")
        except json.JSONDecodeError:
            plan = {}
        return {
            "id": task["id"],
            "session_id": task["session_id"],
            "persona_id": task["persona_id"],
            "title": task["title"],
            "objective": task["objective"],
            "state": task["state"],
            "planner_source": task.get("planner_source") or "model",
            "plan": plan.get("steps") if isinstance(plan, dict) else [],
            "result_text": task.get("result_text") or "",
            "error": task.get("error") or "",
            "created_at": task["created_at"],
            "updated_at": task["updated_at"],
            "completed_at": task.get("completed_at"),
            "steps": public_steps,
            "approvals": [self._approval_public(row) for row in approvals],
            "jobs": [self._job_public(row) for row in jobs],
            "artifacts": artifacts,
        }

    def list_tasks(self, limit: int = 40) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM chief_tasks ORDER BY created_at DESC LIMIT ?",
                                     (max(1, min(100, int(limit))),)).fetchall()
        out = []
        for row in rows:
            task = dict(row)
            steps = self._step_rows(task["id"])
            pending = self.conn.execute(
                "SELECT COUNT(*) AS n FROM chief_approvals WHERE task_id=? AND state='pending'", (task["id"],)
            ).fetchone()["n"]
            out.append({
                "id": task["id"], "title": task["title"], "objective": task["objective"], "state": task["state"],
                "persona_id": task["persona_id"], "planner_source": task.get("planner_source") or "model",
                "created_at": task["created_at"], "updated_at": task["updated_at"],
                "completed_at": task.get("completed_at"), "error": task.get("error") or "",
                "result_preview": (task.get("result_text") or "")[:200],
                "step_count": len(steps),
                "steps_done": sum(1 for s in steps if s["state"] == "COMPLETED"),
                "pending_approvals": int(pending),
            })
        return out

    # ---------------------------------------------------------- task create
    def _set_task_state(self, task_id: str, state: str, **extra) -> dict:
        fields = {"state": state, "updated_at": now_iso()}
        for key in ("error", "completed_at", "result_text", "planner_source", "plan_json"):
            if key in extra:
                fields[key] = extra[key]
        cols = list(fields.keys())
        with self.lock:
            self.conn.execute(
                f"UPDATE chief_tasks SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?",
                (*[fields[c] for c in cols], task_id),
            )
            self.conn.commit()
        row = self._task_row(task_id)
        self._emit("task.updated", {"task_id": task_id, "state": state}, task_id=task_id)
        return row

    def _update_step(self, step_id: int, **fields) -> dict:
        allowed = {"state", "output_json", "error", "started_at", "finished_at"}
        cols = [k for k in fields if k in allowed]
        if cols:
            with self.lock:
                self.conn.execute(
                    f"UPDATE chief_steps SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?",
                    (*[fields[c] for c in cols], step_id),
                )
                self.conn.commit()
        return self._step_row(step_id)

    def _create_approval(self, task: dict, step: dict, agent: dict, egress: dict) -> dict:
        approval_id = _new_id("apr")
        stamp = now_iso()
        ttl = int(self.chief_cfg.get("approval_ttl_seconds", 86400))
        expires = _future_iso(ttl)
        preview = {
            "agent_id": agent["id"],
            "agent_name": agent["name"],
            "skill_id": egress["skill_id"],
            "payload": egress["payload"],
            "redaction_hits": egress["redaction_hits"],
            "will_not_send": ["长期记忆与用户画像", "Persona 提示词/向量", "屏幕/摄像头/音频", "本地文件与路径", "凭据与令牌", "内部任务 ID"],
            "trust": agent.get("trust", "external"),
        }
        title = f"向「{agent['name']}」外派公开调研"
        summary = f"向外部智能体 {agent['name']} 发送最小化公开查询（skill: {egress['skill_id']}）；仅包含 query / constraints / schemaVersion。"
        with self.lock:
            self.conn.execute(
                "INSERT INTO chief_approvals(id,task_id,step_id,kind,title,summary,payload_preview_json,payload_sha256,"
                "agent_id,skill_id,state,created_at,decided_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (approval_id, task["id"], step["id"], "egress", title, summary,
                 json.dumps(preview, ensure_ascii=False), egress["payload_sha256"], agent["id"], egress["skill_id"],
                 "pending", stamp, None, expires),
            )
            self.conn.commit()
            self._update_step(step["id"], state="WAITING_APPROVAL")
        self._audit_egress(
            task_id=task["id"], agent_id=agent["id"], skill_id=egress["skill_id"],
            payload_sha256=egress["payload_sha256"], byte_size=egress["payload_bytes"],
            hits=egress["redaction_hits"], decision="awaiting_approval",
            reason="first_consent_for_agent_skill_or_payload_changed",
        )
        self._emit("approval.created", {"approval_id": approval_id, "task_id": task["id"]}, task_id=task["id"])
        return self._approval_public(self._approval_row(approval_id))

    def _create_task(self, session: dict, persona_id: str, message: str, intent: dict, personality=None) -> dict:
        task_id = _new_id("task")
        stamp = now_iso()
        title = message if len(message) <= 30 else message[:29] + "…"
        with self.lock:
            self.conn.execute(
                "INSERT INTO chief_tasks(id,session_id,persona_id,title,objective,state,planner_source,plan_json,result_text,"
                "error,created_at,updated_at,completed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (task_id, session["id"], persona_id, title, message, "PLANNING", "model", "{}", "", "", stamp, stamp),
            )
            self.conn.commit()
        self._emit("task.created", {"task_id": task_id, "title": title, "objective": message}, task_id=task_id)
        try:
            steps, source = self._plan_task(message, persona_id)
            ext_agent = None
            if any(step["capability"] == "external.research" for step in steps):
                if self._meta_get("dashboard.policy") == '"deny"':
                    raise ValueError("工作台已禁止外部委派")
                ext_agent = self._select_agent("public-research", message)
            with self.lock:
                for index, step in enumerate(steps, start=1):
                    self.conn.execute(
                        "INSERT INTO chief_steps(task_id,idx,step_key,title,kind,capability,args_json,state,output_json,error) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (task_id, index, step["step_key"], step["title"], step["kind"], step["capability"],
                         json.dumps(step["arguments"], ensure_ascii=False), "PENDING", "{}", ""),
                    )
                self.conn.execute(
                    "UPDATE chief_tasks SET plan_json=?, planner_source=?, updated_at=? WHERE id=?",
                    (json.dumps({"steps": steps, "personality": personality}, ensure_ascii=False), source, now_iso(), task_id),
                )
                self.conn.commit()
            self._emit("task.planned", {"task_id": task_id, "planner_source": source, "steps": len(steps)}, task_id=task_id)

            pending_approval = None
            if ext_agent:
                ext_step = next(step for step in self._step_rows(task_id) if step["capability"] == "external.research")
                task = self._task_row(task_id)
                egress = self._prepare_egress(task, ext_step, ext_agent)
                grant = self._active_grant(ext_agent["id"], egress["skill_id"])
                if not grant or self._meta_get("dashboard.policy") == '"ask"':
                    pending_approval = self._create_approval(task, ext_step, ext_agent, egress)
            if pending_approval:
                self._set_task_state(task_id, "AWAITING_APPROVAL")
            else:
                self._set_task_state(task_id, "RUNNING")
                self._start_task_worker(task_id)
        except Exception as exc:  # noqa: BLE001
            self._set_task_state(task_id, "FAILED", error=str(exc), completed_at=now_iso())
            self._emit("task.failed", {"task_id": task_id, "error": str(exc)}, task_id=task_id)
        return self._task_row(task_id)

    # ------------------------------------------------------------ approvals
    def approve_approval(self, approval_id: str) -> dict:
        approval = self._approval_row(approval_id)
        if approval["state"] != "pending":
            raise ValueError(f"审批当前状态为 {approval['state']}，不能重复处理")
        if _is_past(approval.get("expires_at")):
            with self.lock:
                self.conn.execute("UPDATE chief_approvals SET state='expired', decided_at=? WHERE id=?", (now_iso(), approval_id))
                self.conn.commit()
            self._set_task_state(approval["task_id"], "EXPIRED", error="审批已过期", completed_at=now_iso())
            raise ValueError("审批已过期，请重新发起任务")
        stamp = now_iso()
        agent = self._agent_row(approval["agent_id"])
        consent_id = _new_id("consent")
        consent_expires = _future_iso(30 * 86400)
        with self.lock:
            self.conn.execute("UPDATE chief_approvals SET state='approved', decided_at=? WHERE id=?", (stamp, approval_id))
            self.conn.execute(
                "INSERT INTO chief_consents(id,task_id,approval_id,agent_id,card_hash,skill_id,payload_sha256,"
                "data_classes_json,created_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (consent_id, approval["task_id"], approval_id, approval["agent_id"], agent["card_hash"],
                 approval["skill_id"], approval["payload_sha256"], json.dumps(["PUBLIC_QUERY"]), stamp, consent_expires),
            )
            self.conn.execute("UPDATE chief_steps SET state='PENDING', error='' WHERE id=?", (approval["step_id"],))
            self.conn.commit()
        self._create_grant(approval["agent_id"], approval["skill_id"], consent_id)
        self._emit("approval.approved", {"approval_id": approval_id, "task_id": approval["task_id"]}, task_id=approval["task_id"])
        self._set_task_state(approval["task_id"], "RUNNING")
        self._start_task_worker(approval["task_id"])
        return self.get_task(approval["task_id"])

    def reject_approval(self, approval_id: str, reason: str = "") -> dict:
        approval = self._approval_row(approval_id)
        if approval["state"] != "pending":
            raise ValueError(f"审批当前状态为 {approval['state']}，不能处理")
        stamp = now_iso()
        with self.lock:
            self.conn.execute("UPDATE chief_approvals SET state='rejected', decided_at=? WHERE id=?", (stamp, approval_id))
            self.conn.commit()
        self._update_step(approval["step_id"], state="BLOCKED", error="用户拒绝出站授权")
        self._audit_egress(
            task_id=approval["task_id"], agent_id=approval["agent_id"], skill_id=approval["skill_id"],
            payload_sha256=approval["payload_sha256"], hits=[], decision="deny", reason="user_rejected",
        )
        self._set_task_state(approval["task_id"], "GATE_DENIED", error=reason or "用户拒绝了外部委派", completed_at=stamp)
        task = self._task_row(approval["task_id"])
        self._add_message(task["session_id"], "assistant", "好，这次不外发。我只在本地继续处理，或者等你改完再说。",
                          task["persona_id"], meta={"channel": "task_report", "task_id": task["id"], "denied": True})
        self._emit("approval.rejected", {"approval_id": approval_id, "task_id": approval["task_id"]}, task_id=approval["task_id"])
        return self.get_task(approval["task_id"])

    # -------------------------------------------------------------- cancel
    def cancel_task(self, task_id: str) -> dict:
        task = self._task_row(task_id)
        if task["state"] in FINAL_TASK_STATES:
            return self.get_task(task_id)
        event = self._task_cancels.get(task_id)
        if event is not None:
            event.set()
            return self.get_task(task_id)
        # No worker is running (typically AWAITING_APPROVAL): finish inline.
        stamp = now_iso()
        with self.lock:
            self.conn.execute(
                "UPDATE chief_approvals SET state='canceled', decided_at=? WHERE task_id=? AND state='pending'", (stamp, task_id)
            )
            self.conn.execute("UPDATE chief_steps SET state='CANCELED', error='任务已取消' WHERE task_id=? AND state IN ('PENDING','WAITING_APPROVAL')", (task_id,))
            self.conn.commit()
        self._set_task_state(task_id, "CANCELED", error="用户取消了任务", completed_at=stamp)
        self._emit("task.canceled", {"task_id": task_id}, task_id=task_id)
        return self.get_task(task_id)
