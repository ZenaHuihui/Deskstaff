"""A2A registry, grants, egress gate, audit chain and artifact registry."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone

from .a2a import (
    A2AError,
    A2AClient,
    detect_injection,
    extract_artifacts,
    parse_agent_card,
    parts_text,
    scan_and_redact,
    sha256_hex,
    validate_url,
)
from .chief_base import _new_id, now_iso
from .demo_agent import build_agent_card, DemoResearchAgent
from .personas import get_persona


def _future_iso(seconds: int) -> str:
    return (datetime.now().astimezone() + timedelta(seconds=int(seconds))).strftime("%Y-%m-%dT%H:%M:%S%z")


def _is_past(iso: str | None) -> bool:
    if not iso:
        return False
    try:
        value = datetime.fromisoformat(str(iso))
        if value.tzinfo is None:
            value = value.astimezone()
        return value <= datetime.now().astimezone()
    except ValueError:
        return False


class ChiefA2AMixin:
    # ------------------------------------------------------------ agents
    def _agent_public(self, row) -> dict:
        row = dict(row)
        try:
            summary = json.loads(row.get("summary_json") or "{}")
        except json.JSONDecodeError:
            summary = {}
        grants = []
        with self.lock:
            g_rows = self.conn.execute(
                "SELECT * FROM chief_grants WHERE agent_id=? AND revoked_at IS NULL ORDER BY created_at DESC",
                (row["id"],),
            ).fetchall()
        for g in g_rows:
            if not _is_past(g["expires_at"]):
                grants.append({"id": g["id"], "skill_id": g["skill_id"], "expires_at": g["expires_at"],
                               "data_class_max": g["data_class_max"]})
        return {
            "id": row["id"],
            "name": row["name"],
            "card_url": row["card_url"],
            "endpoint_url": row["endpoint_url"],
            "protocol_binding": row["protocol_binding"],
            "protocol_version": row["protocol_version"],
            "card_hash": row["card_hash"],
            "status": row["status"],
            "trust": row["trust"],
            "change_note": row.get("change_note") or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "description": summary.get("description", ""),
            "version": summary.get("version", ""),
            "provider": summary.get("provider", {}),
            "skills": summary.get("skills", []),
            "capabilities": summary.get("capabilities", {}),
            "input_modes": summary.get("input_modes", []),
            "output_modes": summary.get("output_modes", []),
            "security_schemes": summary.get("security_schemes", []),
            "signed": bool(summary.get("signed", False)),
            "active_grants": grants,
        }

    def list_agents(self) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM chief_agents ORDER BY created_at ASC").fetchall()
        return [self._agent_public(row) for row in rows]

    def _agent_row(self, agent_id: str) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_agents WHERE id=?", (agent_id,)).fetchone()
        if not row:
            raise KeyError("外部智能体不存在")
        return dict(row)

    def _upsert_agent_from_card(self, parsed: dict, trust: str = "external") -> dict:
        card_url = str(parsed["card_url"])
        agent_id = "agent_" + hashlib.sha256(card_url.encode("utf-8")).hexdigest()[:10]
        stamp = now_iso()
        summary = {k: v for k, v in parsed.items() if k != "card"}
        change_note = ""
        with self.lock:
            existing = self.conn.execute("SELECT * FROM chief_agents WHERE card_url=?", (card_url,)).fetchone()
            if existing:
                changed = existing["card_hash"] != parsed["card_hash"]
                if changed:
                    change_note = (
                        f"Agent Card 已变更（{str(existing['card_hash'])[:22]}… → {str(parsed['card_hash'])[:22]}…），"
                        "既有授权已撤销，下次委派需要重新确认"
                    )
                    self.conn.execute(
                        "UPDATE chief_grants SET revoked_at=? WHERE agent_id=? AND revoked_at IS NULL",
                        (stamp, existing["id"]),
                    )
                self.conn.execute(
                    "UPDATE chief_agents SET name=?, endpoint_url=?, protocol_binding=?, protocol_version=?, "
                    "card_hash=?, card_json=?, summary_json=?, status='ACTIVE', trust=?, change_note=?, updated_at=? "
                    "WHERE id=?",
                    (parsed["name"], parsed["endpoint_url"], parsed["protocol_binding"], parsed["protocol_version"],
                     parsed["card_hash"], json.dumps(parsed["card"], ensure_ascii=False), json.dumps(summary, ensure_ascii=False),
                     trust, change_note or (existing["change_note"] if not changed else change_note), stamp, existing["id"]),
                )
                agent_id = existing["id"]
            else:
                self.conn.execute(
                    "INSERT INTO chief_agents(id,name,card_url,endpoint_url,protocol_binding,protocol_version,card_hash,"
                    "card_json,summary_json,status,trust,change_note,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (agent_id, parsed["name"], card_url, parsed["endpoint_url"], parsed["protocol_binding"],
                     parsed["protocol_version"], parsed["card_hash"], json.dumps(parsed["card"], ensure_ascii=False),
                     json.dumps(summary, ensure_ascii=False), "ACTIVE", trust, "", stamp, stamp),
                )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM chief_agents WHERE id=?", (agent_id,)).fetchone()
        self._emit("agent.updated", {"agent_id": agent_id, "name": parsed["name"], "change_note": change_note})
        return self._agent_public(row)

    def register_agent(self, card_url: str) -> dict:
        from .a2a import fetch_agent_card
        url = str(card_url or "").strip()
        if not url:
            raise ValueError("card_url 不能为空")
        validate_url(url)
        card = fetch_agent_card(url, timeout=15.0)
        parsed = parse_agent_card(card, url)
        return self._upsert_agent_from_card(parsed, trust="external")

    def ensure_demo_agent(self, base_url: str) -> dict | None:
        if not self.chief_cfg.get("demo_agent_enabled", True):
            return None
        base = str(base_url or "").rstrip("/")
        if not base:
            return None
        card = build_agent_card(base)
        card_url = f"{base}/demo-agent/.well-known/agent-card.json"
        parsed = parse_agent_card(card, card_url)
        return self._upsert_agent_from_card(parsed, trust="local_demo")

    def _select_agent(self, skill_id: str = "public-research", query: str = "") -> dict:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM chief_agents WHERE status='ACTIVE' ORDER BY created_at ASC").fetchall()
        best = None
        best_score = -1
        for row in rows:
            pub = self._agent_public(row)
            skills = pub.get("skills") or []
            score = 0
            for skill in skills:
                sid = str(skill.get("id") or "").lower()
                tags = " ".join(str(t).lower() for t in (skill.get("tags") or []))
                desc = f"{skill.get('name', '')} {skill.get('description', '')}".lower()
                if sid == str(skill_id).lower():
                    score = max(score, 100)
                elif str(skill_id).lower() in sid or any(word in f"{sid} {tags} {desc}" for word in ("research", "调研", "检索")):
                    score = max(score, 60)
            if pub.get("trust") == "local_demo":
                score += 5
            if score > best_score:
                best, best_score = pub, score
        if not best or best_score <= 0:
            raise RuntimeError("尚未注册具备 public-research 能力的外部 A2A 智能体")
        return best

    # ------------------------------------------------------------ grants
    def list_grants(self) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM chief_grants ORDER BY created_at DESC").fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["active"] = not item.get("revoked_at") and not _is_past(item.get("expires_at"))
            try:
                agent = self.conn.execute("SELECT name FROM chief_agents WHERE id=?", (item["agent_id"],)).fetchone()
                item["agent_name"] = agent["name"] if agent else ""
            except Exception:  # noqa: BLE001
                item["agent_name"] = ""
            out.append(item)
        return out

    def _active_grant(self, agent_id: str, skill_id: str):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM chief_grants WHERE agent_id=? AND skill_id=? AND revoked_at IS NULL ORDER BY created_at DESC",
                (agent_id, skill_id),
            ).fetchall()
        for row in rows:
            if not _is_past(row["expires_at"]):
                return dict(row)
        return None

    def _create_grant(self, agent_id: str, skill_id: str, consent_id: str, expires_seconds: int = 30 * 86400) -> dict:
        grant_id = _new_id("grant")
        stamp = now_iso()
        expires = _future_iso(expires_seconds)
        with self.lock:
            self.conn.execute(
                "INSERT INTO chief_grants(id,agent_id,skill_id,data_class_max,consent_id,created_at,expires_at,revoked_at) "
                "VALUES(?,?,?,?,?,?,?,NULL)",
                (grant_id, agent_id, skill_id, "PUBLIC_QUERY", consent_id, stamp, expires),
            )
            self.conn.commit()
        self._emit("grant.created", {"grant_id": grant_id, "agent_id": agent_id, "skill_id": skill_id})
        return {"id": grant_id, "agent_id": agent_id, "skill_id": skill_id, "expires_at": expires}

    def revoke_grant(self, grant_id: str) -> dict:
        stamp = now_iso()
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_grants WHERE id=?", (grant_id,)).fetchone()
            if not row:
                raise KeyError("授权不存在")
            self.conn.execute("UPDATE chief_grants SET revoked_at=? WHERE id=?", (stamp, grant_id))
            self.conn.commit()
        self._emit("grant.revoked", {"grant_id": grant_id})
        return {"id": grant_id, "revoked_at": stamp}

    # ------------------------------------------------------------ audit
    def _last_audit_hash(self) -> str:
        with self.lock:
            row = self.conn.execute("SELECT entry_hash FROM chief_egress_audit ORDER BY id DESC LIMIT 1").fetchone()
        return row["entry_hash"] if row else "genesis"

    def _audit_egress(self, *, task_id: str = "", job_id: str = "", agent_id: str = "", skill_id: str = "",
                      consent_id: str = "", payload_sha256: str = "", byte_size: int = 0,
                      hits: list[str] | None = None, decision: str = "allow", reason: str = "") -> dict:
        stamp = now_iso()
        prev_hash = self._last_audit_hash()
        hits_json = json.dumps(hits or [], ensure_ascii=False)
        canonical = "|".join([stamp, task_id or "", job_id or "", agent_id or "", skill_id or "", consent_id or "",
                              payload_sha256 or "", str(int(byte_size)), hits_json, decision, reason, prev_hash])
        entry_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with self.lock:
            cursor = self.conn.execute(
                "INSERT INTO chief_egress_audit(ts,task_id,job_id,agent_id,skill_id,consent_id,payload_sha256,byte_size,"
                "redaction_hits_json,decision,reason,prev_hash,entry_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (stamp, task_id or "", job_id or "", agent_id or "", skill_id or "", consent_id or "", payload_sha256 or "",
                 int(byte_size), hits_json, decision, reason, prev_hash, entry_hash),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM chief_egress_audit WHERE id=?", (cursor.lastrowid,)).fetchone()
        return self._audit_public(row)

    @staticmethod
    def _audit_public(row) -> dict:
        item = dict(row)
        try:
            item["redaction_hits"] = json.loads(item.pop("redaction_hits_json", "[]") or "[]")
        except json.JSONDecodeError:
            item["redaction_hits"] = []
        item["payload_sha256_short"] = (item.get("payload_sha256") or "")[:16]
        item["entry_hash_short"] = (item.get("entry_hash") or "")[:16]
        return item

    def list_egress_audits(self, limit: int = 100) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM chief_egress_audit ORDER BY id DESC LIMIT ?", (max(1, min(500, int(limit))),)
            ).fetchall()
        return [self._audit_public(row) for row in rows]

    def verify_audit_chain(self) -> dict:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM chief_egress_audit ORDER BY id ASC").fetchall()
        prev = "genesis"
        broken = []
        for row in rows:
            canonical = "|".join([row["ts"], row["task_id"] or "", row["job_id"] or "", row["agent_id"] or "",
                                  row["skill_id"] or "", row["consent_id"] or "", row["payload_sha256"] or "",
                                  str(int(row["byte_size"])), row["redaction_hits_json"] or "[]", row["decision"],
                                  row["reason"] or "", prev])
            expected = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            if row["entry_hash"] != expected or row["prev_hash"] != prev:
                broken.append(row["id"])
            prev = row["entry_hash"]
        return {"ok": not broken, "checked": len(rows), "broken_ids": broken}

    # -------------------------------------------------------- egress gate
    def _prepare_egress(self, task: dict, step: dict, agent: dict) -> dict:
        """Build a minimal whitelisted payload from the task objective (never raw prompts/memory)."""
        try:
            args = json.loads(step.get("args_json") or "{}")
        except json.JSONDecodeError:
            args = {}
        skill_id = str(args.get("skill_id") or "public-research")
        raw_query = str(args.get("query") or task.get("objective") or "").strip()
        redacted, hits = scan_and_redact(raw_query)
        redacted = " ".join(redacted.split())
        if not redacted:
            raise ValueError("出站闸门拦截：载荷在脱敏后为空，无法在不泄露隐私的前提下表达任务")
        payload = {
            "query": redacted[:600],
            "constraints": {"format": "markdown_outline", "language": "zh-CN", "maxLength": 1200},
            "schemaVersion": "1.0",
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return {
            "agent_id": agent["id"],
            "agent_name": agent["name"],
            "agent_card_hash": agent.get("card_hash", ""),
            "skill_id": skill_id,
            "payload": payload,
            "payload_sha256": sha256_hex(canonical),
            "payload_bytes": len(canonical.encode("utf-8")),
            "redaction_hits": hits,
            "data_classes": ["PUBLIC_QUERY"],
            "raw_query_len": len(raw_query),
        }

    # ---------------------------------------------------------------- jobs
    def _job_row(self, job_id: str) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError("外部任务不存在")
        return dict(row)

    def _job_public(self, row) -> dict:
        item = dict(row) if not isinstance(row, dict) else dict(row)
        try:
            agent = self.conn.execute("SELECT name FROM chief_agents WHERE id=?", (item.get("agent_id", ""),)).fetchone()
            item["agent_name"] = agent["name"] if agent else item.get("agent_id", "")
        except Exception:  # noqa: BLE001
            item["agent_name"] = item.get("agent_id", "")
        item["payload_sha256_short"] = (item.get("payload_sha256") or "")[:16]
        return item

    def list_jobs(self, limit: int = 60) -> list[dict]:
        with self.lock:
            rows = self.conn.execute("SELECT * FROM chief_jobs ORDER BY created_at DESC LIMIT ?",
                                     (max(1, min(200, int(limit))),)).fetchall()
        return [self._job_public(row) for row in rows]

    def get_job(self, job_id: str) -> dict:
        return self._job_public(self._job_row(job_id))

    def _update_job(self, job_id: str, **fields) -> dict:
        fields["updated_at"] = now_iso()
        allowed = {"state", "remote_state", "progress_message", "remote_task_id", "attempts", "finished_at",
                   "deadline_at", "consent_id"}
        cols = [k for k in fields if k in allowed]
        if cols:
            with self.lock:
                self.conn.execute(
                    f"UPDATE chief_jobs SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?",
                    (*[fields[c] for c in cols], job_id),
                )
                self.conn.commit()
        row = self._job_public(self._job_row(job_id))
        self._emit("job.updated", {"job": row}, task_id=row.get("task_id", ""))
        return row

    # ----------------------------------------------------------- artifacts
    @staticmethod
    def _artifact_public(row) -> dict:
        item = dict(row) if not isinstance(row, dict) else dict(row)
        try:
            item["injection_flags"] = json.loads(item.pop("injection_flags_json", "[]") or "[]")
        except json.JSONDecodeError:
            item["injection_flags"] = []
        try:
            item["content_json"] = json.loads(item.pop("content_json", "{}") or "{}")
        except json.JSONDecodeError:
            item["content_json"] = {}
        return item

    def _store_external_artifact(self, *, task: dict, job: dict, agent: dict, artifact: dict) -> dict:
        raw_text = str(artifact.get("text") or "")
        if len(raw_text) > 256 * 1024:
            raw_text = raw_text[: 256 * 1024] + "\n…（已截断）"
        flags = detect_injection(raw_text)
        artifact_id = _new_id("art")
        content_json = {
            "artifact_id": artifact.get("artifact_id"),
            "raw_parts": artifact.get("raw_parts") or [],
            "quarantined": True,
            "source_locked": True,
        }
        with self.lock:
            self.conn.execute(
                "INSERT INTO chief_artifacts(id,task_id,job_id,source,agent_id,name,mime_type,trust,content_text,"
                "content_json,sha256,injection_flags_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (artifact_id, task["id"], job["id"], "external", agent["id"], artifact.get("name") or "外部结果",
                 artifact.get("mime_type") or "text/markdown", "UNTRUSTED_EXTERNAL", raw_text,
                 json.dumps(content_json, ensure_ascii=False), sha256_hex(raw_text),
                 json.dumps(flags, ensure_ascii=False), now_iso()),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM chief_artifacts WHERE id=?", (artifact_id,)).fetchone()
        pub = self._artifact_public(row)
        self._emit("artifact.quarantined", {
            "artifact_id": artifact_id, "trust": "UNTRUSTED_EXTERNAL", "injection_flags": flags,
            "task_id": task["id"], "job_id": job["id"],
        }, task_id=task["id"])
        return pub

    def _store_local_artifact(self, *, task: dict, name: str, text: str) -> dict:
        artifact_id = _new_id("doc")
        with self.lock:
            self.conn.execute(
                "INSERT INTO chief_artifacts(id,task_id,job_id,source,agent_id,name,mime_type,trust,content_text,"
                "content_json,sha256,injection_flags_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (artifact_id, task["id"], "", "local", "", name, "text/markdown", "LOCAL_TRUSTED", text,
                 json.dumps({"kind": "deliverable"}, ensure_ascii=False), sha256_hex(text), "[]", now_iso()),
            )
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM chief_artifacts WHERE id=?", (artifact_id,)).fetchone()
        return self._artifact_public(row)

    def list_artifacts(self, task_id: str | None = None, limit: int = 60) -> list[dict]:
        with self.lock:
            if task_id:
                rows = self.conn.execute("SELECT * FROM chief_artifacts WHERE task_id=? ORDER BY created_at DESC",
                                         (task_id,)).fetchall()
            else:
                rows = self.conn.execute("SELECT * FROM chief_artifacts ORDER BY created_at DESC LIMIT ?",
                                         (max(1, min(200, int(limit))),)).fetchall()
        return [self._artifact_public(row) for row in rows]

    def get_artifact(self, artifact_id: str) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_artifacts WHERE id=?", (artifact_id,)).fetchone()
        if not row:
            raise KeyError("产物不存在")
        return self._artifact_public(row)
