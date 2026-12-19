"""Core state, schema, personas, sessions and system status for the Chief demo."""
from __future__ import annotations

import json
import queue
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from .config import DEFAULT_CONFIG, PROJECT_ROOT, deep_merge, public_memory_config, public_model_config
from .embeddings import embedding_provider_catalog
from .model_adapters import OpenAICompatibleAdapter
from .personas import (
    DEFAULT_PERSONA_ID,
    PERSONA_SCHEMA,
    PersonaRegistry,
    PersonaValidationError,
    build_persona_engine,
)
from .remote_model import build_minicpm_adapter, is_minicpm_provider

CAPABILITIES: dict[str, dict] = {
    "local.organize": {
        "id": "local.organize", "title": "本地要点整理", "level": "L0", "kind": "model_only",
        "description": "在本地整理上下文与待办，不产生外部副作用。", "approval": "none",
    },
    "local.summarize": {
        "id": "local.summarize", "title": "本地整理与成稿", "level": "L1", "kind": "model_only",
        "description": "由本地模型整理资料、生成结论或对比表草稿。", "approval": "per_task",
    },
    "local.commit": {
        "id": "local.commit", "title": "写入工作区产物", "level": "L1", "kind": "local_tool",
        "description": "将已校验的结果写入幕僚本地工作区（可撤销）。", "approval": "per_task",
    },
    "external.research": {
        "id": "external.research", "title": "公开资料调研（A2A）", "level": "L2", "kind": "external_agent",
        "description": "向已登记的外部 A2A 智能体发送最小化公开查询并回收结果。",
        "approval": "first_consent_or_payload_change",
    },
    "external.send": {
        "id": "external.send", "title": "外部发送/提交（L3）", "level": "L3", "kind": "external_effect",
        "description": "发送消息、提交表单、支付、删除等不可逆动作；默认拒绝，仅给建议，逐次确认。",
        "approval": "always_deny_in_demo",
    },
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS chief_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chief_sessions (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT DEFAULT '',
    persona_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chief_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    persona_id TEXT,
    meta_json TEXT DEFAULT '{}',
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chief_messages_session ON chief_messages(session_id, id);
CREATE TABLE IF NOT EXISTS chief_tasks (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    persona_id TEXT NOT NULL,
    title TEXT DEFAULT '',
    objective TEXT NOT NULL,
    state TEXT NOT NULL,
    planner_source TEXT DEFAULT 'model',
    plan_json TEXT DEFAULT '{}',
    result_text TEXT DEFAULT '',
    error TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE TABLE IF NOT EXISTS chief_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    step_key TEXT NOT NULL,
    title TEXT DEFAULT '',
    kind TEXT NOT NULL,
    capability TEXT NOT NULL,
    args_json TEXT DEFAULT '{}',
    state TEXT NOT NULL DEFAULT 'PENDING',
    output_json TEXT DEFAULT '{}',
    error TEXT DEFAULT '',
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_chief_steps_task ON chief_steps(task_id, idx);
CREATE TABLE IF NOT EXISTS chief_approvals (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    step_id INTEGER,
    kind TEXT NOT NULL,
    title TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    payload_preview_json TEXT DEFAULT '{}',
    payload_sha256 TEXT DEFAULT '',
    agent_id TEXT DEFAULT '',
    skill_id TEXT DEFAULT '',
    state TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    decided_at TEXT,
    expires_at TEXT
);
CREATE TABLE IF NOT EXISTS chief_consents (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    approval_id TEXT,
    agent_id TEXT NOT NULL,
    card_hash TEXT DEFAULT '',
    skill_id TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    data_classes_json TEXT DEFAULT '[]',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chief_grants (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    data_class_max TEXT DEFAULT 'PUBLIC_QUERY',
    consent_id TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS chief_agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    card_url TEXT UNIQUE NOT NULL,
    endpoint_url TEXT NOT NULL,
    protocol_binding TEXT DEFAULT 'JSONRPC',
    protocol_version TEXT DEFAULT '1.0',
    card_hash TEXT NOT NULL,
    card_json TEXT DEFAULT '{}',
    summary_json TEXT DEFAULT '{}',
    status TEXT DEFAULT 'ACTIVE',
    trust TEXT DEFAULT 'external',
    change_note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chief_jobs (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    step_id INTEGER,
    agent_id TEXT NOT NULL,
    skill_id TEXT NOT NULL,
    consent_id TEXT DEFAULT '',
    remote_task_id TEXT DEFAULT '',
    context_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    state TEXT NOT NULL,
    remote_state TEXT DEFAULT '',
    progress_message TEXT DEFAULT '',
    attempts INTEGER DEFAULT 1,
    deadline_at TEXT,
    payload_sha256 TEXT DEFAULT '',
    payload_bytes INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE TABLE IF NOT EXISTS chief_egress_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    task_id TEXT DEFAULT '',
    job_id TEXT DEFAULT '',
    agent_id TEXT DEFAULT '',
    skill_id TEXT DEFAULT '',
    consent_id TEXT DEFAULT '',
    payload_sha256 TEXT DEFAULT '',
    byte_size INTEGER DEFAULT 0,
    redaction_hits_json TEXT DEFAULT '[]',
    decision TEXT NOT NULL,
    reason TEXT DEFAULT '',
    prev_hash TEXT DEFAULT '',
    entry_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chief_artifacts (
    id TEXT PRIMARY KEY,
    task_id TEXT DEFAULT '',
    job_id TEXT DEFAULT '',
    source TEXT DEFAULT 'external',
    agent_id TEXT DEFAULT '',
    name TEXT DEFAULT '',
    mime_type TEXT DEFAULT 'text/markdown',
    trust TEXT DEFAULT 'UNTRUSTED_EXTERNAL',
    content_text TEXT DEFAULT '',
    content_json TEXT DEFAULT '{}',
    sha256 TEXT DEFAULT '',
    injection_flags_json TEXT DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chief_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    type TEXT NOT NULL,
    task_id TEXT DEFAULT '',
    payload_json TEXT DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS chief_realtime_sessions (
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    persona_id TEXT DEFAULT '',
    status TEXT NOT NULL,
    inputs_json TEXT DEFAULT '{}',
    config_json TEXT DEFAULT '{}',
    limits_json TEXT DEFAULT '{}',
    stats_json TEXT DEFAULT '{}',
    error TEXT DEFAULT '',
    close_reason TEXT DEFAULT '',
    remote_session_id TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT,
    closed_at TEXT,
    transcript TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS chief_proactive_runs (
    id TEXT PRIMARY KEY,
    scenario_id TEXT NOT NULL,
    checkpoint_id TEXT DEFAULT '',
    persona_id TEXT DEFAULT '',
    adapter TEXT DEFAULT '',
    model TEXT DEFAULT '',
    status TEXT NOT NULL,
    passed INTEGER NOT NULL DEFAULT 0,
    score REAL DEFAULT 0,
    latency_ms REAL DEFAULT 0,
    parse_error TEXT DEFAULT '',
    raw_json TEXT DEFAULT '{}',
    result_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chief_proactive_runs_created ON chief_proactive_runs(created_at);
"""


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class ChiefEventHub:
    """In-process pub/sub used by the developer console SSE stream."""

    def __init__(self):
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue] = []
        self._seq = 0

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=500)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event: dict) -> dict:
        with self._lock:
            self._seq += 1
            event = {**event, "seq": self._seq}
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(event)
            except queue.Full:
                pass
        return event

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)


def build_chief_adapters(config: dict):
    provider = str((config.get("model") or {}).get("provider", "mock")).lower()
    if provider == "mock":
        from .chief_mock import ChiefMockAdapter
        return ChiefMockAdapter("realtime", config), ChiefMockAdapter("offline", config)
    if provider == "hackson":
        from .hackson_model import HacksonAdapter
        return HacksonAdapter("realtime", config), HacksonAdapter("offline", config)
    if is_minicpm_provider(provider):
        return build_minicpm_adapter("realtime", config), build_minicpm_adapter("offline", config)
    if provider in {"openai", "openai_compatible", "local"}:
        model_cfg = config["model"]
        return OpenAICompatibleAdapter("realtime", model_cfg["realtime"]), OpenAICompatibleAdapter("offline", model_cfg["offline"])
    raise ValueError(f"不支持的 model.provider: {provider}")


class ChiefBase:
    def __init__(self, config: dict, store, memory, db_path=None, hub: ChiefEventHub | None = None):
        self.config = config
        self.chief_cfg = deep_merge(DEFAULT_CONFIG["chief"], config.get("chief") or {})
        self.store = store
        self.memory = memory
        self.db_path = Path(db_path) if db_path else store.db_path
        self.hub = hub or ChiefEventHub()
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()
        persona_dir_raw = str(self.chief_cfg.get("persona_dir") or "data/personas")
        persona_dir = Path(persona_dir_raw)
        if not persona_dir.is_absolute():
            persona_dir = (PROJECT_ROOT / persona_dir).resolve()
        self.persona_registry = PersonaRegistry(custom_dir=persona_dir)
        self.realtime_adapter, self.offline_adapter = build_chief_adapters(config)
        profiles = getattr(self.realtime_adapter, "profiles", None)
        self.workspace_defaults = {}
        if profiles:
            from .dashboard import vector
            self.workspace_defaults = self.persona_registry.register_workspace()
            profiles.update({pid: vector(v) for pid, v in self.workspace_defaults.items()})
        self.persona_engine = build_persona_engine(
            "vector" if profiles else "prompt", profiles=profiles, registry=self.persona_registry)
        self._task_cancels: dict[str, threading.Event] = {}
        self._seed_warning = ""
        self._seed_chief_memories()
        self._ensure_main_session()
        if self.workspace_defaults:
            from .dashboard import restore_workspace
            restore_workspace(self)

    # ------------------------------------------------------------------- meta
    def _meta_get(self, key: str, default: str = "") -> str:
        with self.lock:
            row = self.conn.execute("SELECT value FROM chief_meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def _meta_set(self, key: str, value: str) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO chief_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self.conn.commit()

    def close(self) -> None:
        try:
            with self.lock:
                self.conn.close()
        except Exception:  # noqa: BLE001
            pass

    def _emit(self, type_: str, data: dict, task_id: str = "") -> dict:
        stamp = now_iso()
        try:
            with self.lock:
                self.conn.execute(
                    "INSERT INTO chief_events(ts,type,task_id,payload_json) VALUES(?,?,?,?)",
                    (stamp, type_, task_id or "", json.dumps(data, ensure_ascii=False)),
                )
                self.conn.commit()
        except Exception:  # noqa: BLE001
            pass
        return self.hub.publish({"type": type_, "task_id": task_id or "", "ts": stamp, "data": data})

    # ---------------------------------------------------------------- seeding
    def _seed_chief_memories(self) -> None:
        if not self.chief_cfg.get("seed_memories", True):
            return
        try:
            if self.store.get_memories(limit=1):
                return
        except Exception:  # noqa: BLE001
            return
        seeds = [
            {"type": "semantic", "key": "report_style_preference",
             "content": "用户希望汇报先给结论，再列不超过三条关键理由，尽量不绕弯子。",
             "tags": ["沟通偏好", "汇报"], "importance": 0.78, "confidence": 0.86},
            {"type": "procedural", "key": "weekly_meeting",
             "content": "每周三下午有例会，会前需要准备进度、关键数据和可能被追问的问题。",
             "tags": ["例会", "日程", "待办"], "importance": 0.82, "confidence": 0.86},
            {"type": "semantic", "key": "morning_coffee",
             "content": "用户早上习惯喝一杯美式咖啡。",
             "tags": ["生活习惯", "饮品"], "importance": 0.52, "confidence": 0.78},
            {"type": "procedural", "key": "current_focus",
             "content": "用户正在推进一份方案，当前优先做资料整理与竞品对比，下午开会要用。",
             "tags": ["任务进度", "资料整理", "竞品对比"], "importance": 0.8, "confidence": 0.82},
        ]
        for item in seeds:
            try:
                self.store.create_memory(item, session_id="main", source="chief_seed", reason="幕僚演示种子记忆")
            except Exception as exc:  # noqa: BLE001
                self._seed_warning = f"种子记忆写入失败（Embedding 不可用？）：{type(exc).__name__}: {exc}"
                break

    # --------------------------------------------------------------- sessions
    def _ensure_main_session(self) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_sessions WHERE id='main'").fetchone()
            if row:
                return dict(row)
            stamp = now_iso()
            self.conn.execute(
                "INSERT INTO chief_sessions(id,kind,title,persona_id,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                ("main", "main", "主会话", self.get_active_persona_id(), "active", stamp, stamp),
            )
            self.conn.commit()
            return dict(self.conn.execute("SELECT * FROM chief_sessions WHERE id='main'").fetchone())

    def get_active_persona_id(self) -> str:
        pid = self._meta_get("active_persona_id", "") or str(self.chief_cfg.get("default_persona") or DEFAULT_PERSONA_ID)
        return pid if self.persona_registry.exists(pid) else DEFAULT_PERSONA_ID

    def _get_session(self, session_id: str) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT * FROM chief_sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            raise KeyError("会话不存在")
        return dict(row)

    def _resolve_session(self, session_id: str | None) -> dict:
        if session_id:
            return self._get_session(str(session_id))
        return self._ensure_main_session()

    # --------------------------------------------------------------- personas
    def list_personas(self) -> list[dict]:
        active = self.get_active_persona_id()
        out = []
        for card in self.persona_registry.cards():
            out.append({**self.persona_engine.public(card.id), "active": card.id == active})
        return out

    def persona_catalog(self) -> dict:
        return {
            "protocol": PERSONA_SCHEMA,
            "personas": self.list_personas(),
            "active_persona_id": self.get_active_persona_id(),
            "engine": self.persona_engine.engine_name,
            "custom_dir": str(self.persona_registry.custom_dir),
            "invalid_custom": list(self.persona_registry.invalid_custom),
        }

    def persona_schema(self) -> dict:
        return {
            "protocol": PERSONA_SCHEMA,
            "schema": self.persona_registry.schema(),
            "example": self.persona_registry.export_spec(DEFAULT_PERSONA_ID),
            "custom_dir": str(self.persona_registry.custom_dir),
            "allowed_tools": list(self.persona_registry.get(DEFAULT_PERSONA_ID).tool_allowlist),
            "docs": "将 *.persona.json 放入 chief.persona_dir 或 POST /api/chief/personas；内置 id（linyan/adou/chenmo）保留。",
        }

    def validate_persona(self, spec) -> dict:
        return self.persona_registry.validate(spec)

    def get_persona_spec(self, persona_id: str) -> dict:
        card = self.persona_registry.get(persona_id, fallback=False)
        return {"persona": self.persona_engine.public(card.id), "spec": card.to_spec()}

    def save_custom_persona(self, spec: dict, persona_id: str | None = None) -> dict:
        if not isinstance(spec, dict):
            raise ValueError("人格定义必须是 JSON 对象")
        spec = dict(spec)
        if persona_id is not None:
            spec["id"] = persona_id
        card = self.persona_registry.save_custom(spec)
        was_active = self.get_active_persona_id() == card.id
        self._emit("persona.custom_saved", {"persona_id": card.id, "name": card.name})
        if was_active:
            self._emit("persona.updated", {"active_persona_id": card.id})
        return {"persona": {**self.persona_engine.public(card.id), "active": was_active}, "spec": card.to_spec()}

    def delete_custom_persona(self, persona_id: str) -> dict:
        was_active = self.get_active_persona_id() == persona_id
        deleted = self.persona_registry.delete_custom(persona_id)
        fallback_id = self.get_active_persona_id() if not was_active or self.persona_registry.exists(persona_id) else DEFAULT_PERSONA_ID
        if was_active:
            self._meta_set("active_persona_id", DEFAULT_PERSONA_ID)
            with self.lock:
                self.conn.execute("UPDATE chief_sessions SET persona_id=?, updated_at=? WHERE id='main'", (DEFAULT_PERSONA_ID, now_iso()))
                self.conn.commit()
            fallback_id = DEFAULT_PERSONA_ID
            self._emit("persona.updated", {"active_persona_id": fallback_id})
        self._emit("persona.custom_deleted", {"persona_id": persona_id, "deleted": deleted})
        return {"persona_id": persona_id, "deleted": deleted, "active_persona_id": fallback_id}

    def set_active_persona(self, persona_id: str) -> dict:
        if not self.persona_registry.exists(persona_id):
            raise ValueError("未知的人格 ID")
        self._meta_set("active_persona_id", persona_id)
        with self.lock:
            self.conn.execute("UPDATE chief_sessions SET persona_id=?, updated_at=? WHERE id='main'", (persona_id, now_iso()))
            self.conn.commit()
        self._emit("persona.updated", {"active_persona_id": persona_id})
        return {"active_persona_id": persona_id, "persona": self.persona_engine.public(persona_id)}

    def list_trials(self) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT s.*, (SELECT COUNT(*) FROM chief_messages m WHERE m.session_id=s.id) AS message_count "
                "FROM chief_sessions s WHERE s.kind='trial' ORDER BY s.created_at DESC"
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["persona_name"] = self.persona_registry.get(item["persona_id"]).name
            out.append(item)
        return out

    def start_trial(self, persona_id: str) -> dict:
        if not self.persona_registry.exists(persona_id):
            raise ValueError("未知的人格 ID")
        trial_id = _new_id("trial")
        stamp = now_iso()
        card = self.persona_registry.get(persona_id)
        with self.lock:
            self.conn.execute(
                "INSERT INTO chief_sessions(id,kind,title,persona_id,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                (trial_id, "trial", f"试聘 · {card.name}", persona_id, "active", stamp, stamp),
            )
            self.conn.commit()
        self._emit("trial.started", {"trial_id": trial_id, "persona_id": persona_id})
        return {
            "trial": {"id": trial_id, "kind": "trial", "title": f"试聘 · {card.name}", "persona_id": persona_id,
                      "status": "active", "created_at": stamp, "message_count": 0, "persona_name": card.name},
            "persona": self.persona_engine.public(persona_id),
        }

    def _trial(self, trial_id: str) -> dict:
        session = self._get_session(trial_id)
        if session["kind"] != "trial":
            raise ValueError("不是试聘会话")
        return session

    def adopt_trial(self, trial_id: str) -> dict:
        trial = self._trial(trial_id)
        if trial["kind"] != "trial":
            raise ValueError("不是试聘会话")
        stamp = now_iso()
        with self.lock:
            self.conn.execute("UPDATE chief_sessions SET status='adopted', updated_at=? WHERE id=?", (stamp, trial_id))
            self.conn.execute("UPDATE chief_sessions SET status='eliminated', updated_at=? WHERE kind='trial' AND status='active' AND id<>?", (stamp, trial_id))
            self.conn.execute("UPDATE chief_sessions SET persona_id=?, updated_at=? WHERE id='main'", (trial["persona_id"], stamp))
            self.conn.commit()
        self._meta_set("active_persona_id", trial["persona_id"])
        self._emit("trial.adopted", {"trial_id": trial_id, "persona_id": trial["persona_id"]})
        return {"active_persona_id": trial["persona_id"], "trial_id": trial_id, "persona": self.persona_engine.public(trial["persona_id"])}

    def eliminate_trial(self, trial_id: str) -> dict:
        self._trial(trial_id)
        with self.lock:
            count = self.conn.execute("SELECT COUNT(*) AS n FROM chief_messages WHERE session_id=?", (trial_id,)).fetchone()["n"]
            self.conn.execute("DELETE FROM chief_messages WHERE session_id=?", (trial_id,))
            self.conn.execute("DELETE FROM chief_sessions WHERE id=?", (trial_id,))
            self.conn.commit()
        self._emit("trial.eliminated", {"trial_id": trial_id, "deleted_messages": int(count)})
        return {"trial_id": trial_id, "deleted": True, "deleted_messages": int(count)}

    # --------------------------------------------------------------- messages
    def _add_message(self, session_id: str, role: str, content: str, persona_id: str, meta: dict | None = None) -> dict:
        stamp = now_iso()
        with self.lock:
            cursor = self.conn.execute(
                "INSERT INTO chief_messages(session_id,role,content,persona_id,meta_json,ts) VALUES(?,?,?,?,?,?)",
                (session_id, role, str(content), persona_id or "", json.dumps(meta or {}, ensure_ascii=False), stamp),
            )
            self.conn.execute("UPDATE chief_sessions SET updated_at=? WHERE id=?", (stamp, session_id))
            self.conn.commit()
            row = self.conn.execute("SELECT * FROM chief_messages WHERE id=?", (cursor.lastrowid,)).fetchone()
        return self._message_public(dict(row))

    @staticmethod
    def _message_public(row: dict) -> dict:
        try:
            meta = json.loads(row.get("meta_json") or "{}")
        except json.JSONDecodeError:
            meta = {}
        return {
            "id": row["id"], "session_id": row["session_id"], "role": row["role"],
            "content": row["content"], "persona_id": row.get("persona_id") or "",
            "meta": meta, "ts": row["ts"],
        }

    def list_messages(self, session_id: str | None = None, limit: int = 200) -> list[dict]:
        session = self._resolve_session(session_id)
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM (SELECT * FROM chief_messages WHERE session_id=? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (session["id"], max(1, min(500, int(limit)))),
            ).fetchall()
        return [self._message_public(dict(row)) for row in rows]

    # ---------------------------------------------------------------- status
    def _adapter_meta(self, adapter) -> dict:
        if hasattr(adapter, "meta"):
            return adapter.meta()
        return {
            "adapter": getattr(adapter, "adapter_name", adapter.__class__.__name__),
            "mode": getattr(adapter, "mode", "unknown"),
            "model": getattr(adapter, "model", "unknown"),
            "endpoint": getattr(adapter, "endpoint", ""),
        }

    def system_status(self) -> dict:
        try:
            mem_status = self.memory.status()
        except Exception as exc:  # noqa: BLE001
            mem_status = {"ready": False, "embedding": {"provider": "unknown", "model": "unknown", "mode": "unknown"},
                          "vector_store": {}, "warnings": [f"记忆状态读取失败：{exc}"], "counts": {}}
        model_cfg = self.config.get("model") or {}
        active_id = self.get_active_persona_id()
        counts = {
            "tasks": self._count("chief_tasks"),
            "pending_approvals": self._count("chief_approvals", "state='pending'"),
            "agents": self._count("chief_agents"),
            "active_grants": self._count("chief_grants", "revoked_at IS NULL"),
            "jobs": self._count("chief_jobs"),
            "egress_records": self._count("chief_egress_audit"),
            "artifacts": self._count("chief_artifacts"),
            "realtime_sessions": self._count("chief_realtime_sessions"),
        }
        warnings = list(mem_status.get("warnings") or [])
        if self._seed_warning:
            warnings.append(self._seed_warning)
        return {
            "service": "chief-of-staff-demo",
            "version": "0.3.0",
            "version_label": "v0.3",
            "time": now_iso(),
            "model": {
                "display_name": model_cfg.get("display_name") or model_cfg.get("provider") or "mock",
                "provider": str(model_cfg.get("provider") or "mock"),
                "realtime": self._adapter_meta(self.realtime_adapter),
                "offline": self._adapter_meta(self.offline_adapter),
            },
            "embedding": mem_status.get("embedding") or {},
            "vector_store": mem_status.get("vector_store") or {},
            "embedding_catalog": embedding_provider_catalog(),
            "memory_counts": mem_status.get("counts") or {},
            "warnings": warnings,
            "persona": {
                "active_id": active_id,
                "active": self.persona_engine.public(active_id),
                "engine": self.persona_engine.engine_name,
                "engine_note": self.persona_engine.note,
                "protocol": PERSONA_SCHEMA,
            },
            "realtime": self.realtime_capabilities() if hasattr(self, "realtime_capabilities") else {},
            "config": {
                "model": public_model_config(self.config),
                "memory": public_memory_config(self.config),
                "chief": dict(self.chief_cfg),
            },
            "capabilities": list(CAPABILITIES.values()),
            "counts": counts,
            "events_count": self._count("chief_events"),
        }

    def _count(self, table: str, where: str = "") -> int:
        if table not in {"chief_tasks", "chief_approvals", "chief_agents", "chief_grants", "chief_jobs",
                         "chief_egress_audit", "chief_artifacts", "chief_events", "chief_realtime_sessions"}:
            return 0
        sql = f"SELECT COUNT(*) AS n FROM {table}" + (f" WHERE {where}" if where else "")
        with self.lock:
            row = self.conn.execute(sql).fetchone()
        return int(row["n"]) if row else 0
