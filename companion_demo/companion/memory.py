"""SQLite persistence for working memory, long-term memory, events, and traces."""
from __future__ import annotations

import hashlib
import json
import math
import random
import sqlite3
import string
import threading
import time
from datetime import datetime
from pathlib import Path

from .config import DEFAULT_CONFIG
from .embeddings import cosine
from .vector_index import LocalVectorIndex, pack_vector, unpack_vector

MEMORY_TYPES = ("semantic", "episodic", "procedural")
MEMORY_TYPE_LABELS = {
    "semantic": "语义记忆",
    "episodic": "情景记忆",
    "procedural": "程序性记忆",
}

DEFAULT_RETRIEVAL = {
    **DEFAULT_CONFIG["memory"]["retrieval"],
    "weights": dict(DEFAULT_CONFIG["memory"]["retrieval"]["weights"]),
}
DEFAULT_VECTOR_STORE = dict(DEFAULT_CONFIG["memory"]["vector_store"])
DEFAULT_MAINTENANCE = dict(DEFAULT_CONFIG["memory"]["maintenance"])
LEGACY_TERM = "小\u6816"  # old placeholder name, migrated out of stored records
NEUTRAL_TERM = "助手"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def clamp(value, low: float, high: float, fallback: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if math.isnan(number) or math.isinf(number):
        return fallback
    return max(low, min(high, number))


def loads(value, fallback):
    if value is None or value == "":
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def new_id(prefix: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    suffix = "".join(random.choices(string.ascii_lowercase + string.digits, k=4))
    return f"{prefix}_{stamp}_{suffix}"


def empty_working() -> dict:
    stamp = now_iso()
    return {
        "scene": "尚未开始，等待第一条感知信号",
        "presence": "unknown",
        "focus": {
            "app": "",
            "task": "",
            "since": None,
            "page_switches": 0,
            "page_switch_window": [],
        },
        "active_goal": "",
        "open_loops": [],
        "recent_events": [],
        "recent_turns": [],
        "active_triggers": {},
        "last_user_message": "",
        "mood": "calm",
        "updated_at": stamp,
    }


SEED_MEMORIES = [
    {
        "type": "semantic",
        "key": "user_reminder_style",
        "content": "用户偏好简短、自然的提醒，不喜欢被重复催促。",
        "tags": ["偏好", "提醒", "沟通"],
        "importance": 0.82,
        "confidence": 0.9,
    },
    {
        "type": "semantic",
        "key": "focus_break_habit",
        "content": "用户连续专注约 45 分钟后容易忘记起身活动，此时提醒休息比较合适。",
        "tags": ["习惯", "休息", "专注"],
        "importance": 0.75,
        "confidence": 0.82,
    },
    {
        "type": "procedural",
        "key": "ppt_unfinished",
        "content": "昨天未完成：项目方案还剩最后两页，今天可以接着收尾；相关资料已经整理过。",
        "tags": ["任务", "PPT", "进度", "未完成"],
        "importance": 0.9,
        "confidence": 0.88,
    },
    {
        "type": "episodic",
        "key": "yesterday_review",
        "content": "昨天和助手一起梳理了方案资料，约定今天先接着完成剩余页面。",
        "tags": ["共同经历", "方案", "昨天"],
        "importance": 0.68,
        "confidence": 0.8,
    },
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    scenario TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS working_memory (
    session_id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL,
    key TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    tags TEXT NOT NULL DEFAULT '[]',
    importance REAL NOT NULL DEFAULT 0.6,
    confidence REAL NOT NULL DEFAULT 0.7,
    strength REAL NOT NULL DEFAULT 1.0,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_accessed_at TEXT,
    access_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    embedding BLOB,
    embedding_signature TEXT NOT NULL DEFAULT '',
    embedding_dim INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_memories_type_status ON memories(type, status);
CREATE TABLE IF NOT EXISTS memory_ops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    action TEXT NOT NULL,
    memory_id INTEGER,
    memory_type TEXT,
    memory_key TEXT,
    before_json TEXT,
    after_json TEXT,
    reason TEXT,
    session_id TEXT,
    trace_id TEXT
);
CREATE TABLE IF NOT EXISTS perception_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    source TEXT NOT NULL,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    outcome_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_session ON perception_events(session_id, id);
CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    kind TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id);
CREATE TABLE IF NOT EXISTS traces (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL,
    mode TEXT NOT NULL,
    adapter TEXT,
    model TEXT,
    endpoint TEXT,
    status TEXT NOT NULL,
    latency_ms REAL,
    ttft_ms REAL,
    request_json TEXT,
    response_json TEXT,
    meta_json TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_traces_ts ON traces(ts);
CREATE TABLE IF NOT EXISTS feed (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    type TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feed_session ON feed(session_id, id);
"""


class MemoryStore:
    def __init__(self, db_path: str | Path, embedder, seed: bool = True,
                 retrieval: dict | None = None, vector_store: dict | None = None,
                 maintenance: dict | None = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.embedder = embedder
        self.lock = threading.RLock()
        self.retrieval = {**DEFAULT_RETRIEVAL, **dict(retrieval or {})}
        self.retrieval["weights"] = {
            **DEFAULT_RETRIEVAL["weights"],
            **dict((retrieval or {}).get("weights") or {}),
        }
        self.vector_config = {**DEFAULT_VECTOR_STORE, **dict(vector_store or {})}
        self.maintenance_config = {**DEFAULT_MAINTENANCE, **dict(maintenance or {})}
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.vector_index = LocalVectorIndex(self.conn)
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()
            self.vector_index.ensure_schema()
            self._migrate_legacy_identity()
            self._migrate_remove_removed_client_data()
            if seed:
                self._seed_if_needed()
            self.embedding_space = self.ensure_embedding_space()
            if self.get_meta("last_maintenance_at") is None:
                self.set_meta("last_maintenance_at", now_iso())

    # ------------------------------------------------------- embedding space
    def _embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if hasattr(self.embedder, "embed_batch"):
            vectors = self.embedder.embed_batch(texts)
        else:
            vectors = self.embedder.embed(texts)
        if len(vectors) != len(texts):
            raise RuntimeError(f"Embedding 返回数量不匹配：请求 {len(texts)}，返回 {len(vectors)}")
        dims = {len(vector) for vector in vectors}
        if len(dims) > 1:
            raise RuntimeError(f"Embedding 返回了不一致的维度: {sorted(dims)}")
        if dims:
            dim = dims.pop()
            configured = int(getattr(self.embedder, "dimension", 0) or 0)
            if configured and dim != configured:
                raise RuntimeError(f"Embedding 维度不一致：配置 {configured}，实际 {dim}")
            self.embedder.dimension = dim
        return vectors

    def _embedding_signature(self) -> str:
        return str(getattr(self.embedder, "signature", "") or f"{getattr(self.embedder, 'provider', 'unknown')}:{getattr(self.embedder, 'model', 'unknown')}")

    def _effective_dimension(self) -> int:
        """Configured/detected embedder dimension, falling back to index metadata."""
        return int(getattr(self.embedder, "dimension", 0) or 0) or int(self.get_meta("embedding_dimension", "0") or 0)

    def _store_embedding_meta(self, commit: bool = True) -> None:
        stamp = now_iso()
        entries = {
            "embedding_signature": self._embedding_signature(),
            "embedding_dimension": str(self._effective_dimension()),
            "embedding_model": str(getattr(self.embedder, "model", "")),
            "embedding_provider": str(getattr(self.embedder, "provider", "")),
            "embedding_indexed_at": stamp,
        }
        for key, value in entries.items():
            self.conn.execute(
                "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
        if commit:
            self.conn.commit()

    def ensure_embedding_space(self) -> dict:
        """Make stored vectors compatible with the configured embedder.

        * same signature and no mismatched rows -> no-op
        * same signature but mismatched rows -> reindex those rows
        * legacy rows without signature -> backfill only when vector length
          already matches; otherwise run a full reindex
        * different signature -> rebuild the entire index in a transaction
        """
        with self.lock:
            signature = self._embedding_signature()
            dimension = self._effective_dimension()
            stored = self.get_meta("embedding_signature")
            stats = self.vector_index.statistics(signature, dimension)
            if stored == signature:
                if stats["mismatched_vectors"] == 0:
                    self._store_embedding_meta(commit=True)
                    return {"action": "none", "reindexed": 0, "signature": signature,
                            "dimension": dimension}
                result = self.reindex_all("检测到向量签名不一致，自动重建索引")
                result["action"] = "reindex"
                return result
            if not stored:
                self.vector_index.backfill_legacy_signature(signature, dimension)
                remaining = self.vector_index.statistics(signature, dimension)
                if remaining["mismatched_vectors"] == 0:
                    self._store_embedding_meta(commit=True)
                    return {"action": "backfill", "reindexed": 0, "signature": signature,
                            "dimension": dimension}
            reason = (
                f"Embedding 空间由 {stored} 切换为 {signature}，自动重建索引"
                if stored else "旧向量缺少 Embedding 空间签名，自动重建索引"
            )
            result = self.reindex_all(reason)
            result["action"] = "reindex"
            return result

    def reindex_all(self, reason: str = "手动重建向量索引", session_id: str | None = None,
                    trace_id: str | None = None) -> dict:
        """Re-embed every stored memory (including archived rows) safely."""
        with self.lock:
            started = time.perf_counter()
            rows = self.conn.execute(
                "SELECT id, type, key, content, tags FROM memories ORDER BY id ASC"
            ).fetchall()
            signature = self._embedding_signature()
            texts = []
            for row in rows:
                tags = loads(row["tags"], [])
                texts.append(" ".join([row["content"], row["key"] or "", " ".join(tags), row["type"] or ""]))
            try:
                vectors = self._embed_texts(texts)
                dimension = len(vectors[0]) if vectors else int(getattr(self.embedder, "dimension", 0) or 0)
                for row, vector in zip(rows, vectors):
                    self.vector_index.upsert(int(row["id"]), vector, signature)
                elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
                summary = {
                    "action": "reindex",
                    "reindexed": len(rows),
                    "signature": signature,
                    "dimension": dimension,
                    "model": str(getattr(self.embedder, "model", "")),
                    "provider": str(getattr(self.embedder, "provider", "")),
                    "elapsed_ms": elapsed_ms,
                    "reason": reason,
                    "ts": now_iso(),
                }
                self._store_embedding_meta(commit=False)
                self.conn.execute(
                    "INSERT INTO meta(key,value) VALUES('last_reindex', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (json.dumps(summary, ensure_ascii=False),),
                )
                self._log_op("reindex", None, None, None, None, summary, reason, session_id, trace_id)
                self.conn.commit()
                return summary
            except Exception:
                self.conn.rollback()
                raise

    def _ensure_embedding_space(self) -> None:  # compatibility wrapper for callers/tests
        self.ensure_embedding_space()

    def _migrate_legacy_identity(self) -> None:
        """Replace the retired placeholder name in pre-existing local data."""
        if self.get_meta("identity_migrated_v2") == "1":
            return
        changed_memories: list[int] = []
        affected_rows = 0
        text_columns = {
            "memories": ("content", "tags", "key"),
            "memory_ops": ("before_json", "after_json", "reason", "memory_key"),
            "sessions": ("title", "scenario"),
            "working_memory": ("data",),
            "perception_events": ("label", "payload_json", "outcome_json"),
            "turns": ("text", "meta_json"),
            "traces": ("request_json", "response_json", "meta_json", "error"),
            "feed": ("payload_json",),
        }
        marker = "%" + LEGACY_TERM + "%"
        for table, columns in text_columns.items():
            for column in columns:
                try:
                    rows = self.conn.execute(
                        f"SELECT rowid AS rid FROM {table} WHERE {column} LIKE ?", (marker,)
                    ).fetchall()
                except sqlite3.OperationalError:
                    continue
                if not rows:
                    continue
                if table == "memories" and column == "content":
                    changed_memories = [int(row["rid"]) for row in rows]
                self.conn.execute(
                    f"UPDATE {table} SET {column}=REPLACE({column}, ?, ?) WHERE {column} LIKE ?",
                    (LEGACY_TERM, NEUTRAL_TERM, marker),
                )
                affected_rows += len(rows)
        now = now_iso()
        for memory_id in changed_memories:
            self.conn.execute(
                "UPDATE memories SET embedding=NULL, embedding_signature='', embedding_dim=0, updated_at=? WHERE id=?",
                (now, memory_id),
            )
        if changed_memories:
            self._log_op(
                "migration", None, None, None, None,
                {"migrated_memories": changed_memories, "removed_legacy_name": True},
                "迁移已归档的旧称呼为中性表述，并触发相关向量重建", None, None,
            )
        self.conn.execute(
            "INSERT INTO meta(key,value) VALUES('identity_migrated_v2','1') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        self.conn.commit()

    def _migrate_remove_removed_client_data(self) -> None:
        """Drop runtime rows produced by the retired built-in client (if any)."""
        if self.get_meta("client_data_cleaned_v1") == "1":
            return
        self.conn.execute("DELETE FROM feed")
        self.conn.execute("DELETE FROM perception_events WHERE source='pet'")
        self.conn.execute(
            "DELETE FROM traces WHERE request_json LIKE '%\"source\": \"pet\"%' "
            "OR request_json LIKE '%\"source\":\"pet\"%'"
        )
        self.conn.execute(
            "DELETE FROM turns WHERE meta_json LIKE '%\"intent\": \"playful\"%' "
            "OR meta_json LIKE '%\"intent\":\"playful\"%' OR text LIKE '%摸到啦%'"
        )
        self.conn.execute(
            "INSERT INTO meta(key,value) VALUES('client_data_cleaned_v1','1') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        self.conn.commit()

    # ------------------------------------------------------------------ meta
    def get_meta(self, key: str, default=None):
        with self.lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            self.conn.commit()

    # --------------------------------------------------------------- sessions
    def create_session(self, title: str = "实时会话", scenario: str = "") -> dict:
        stamp = now_iso()
        sid = new_id("s")
        with self.lock:
            self.conn.execute(
                "UPDATE sessions SET status='ended', ended_at=? WHERE status='active'", (stamp,)
            )
            self.conn.execute(
                "INSERT INTO sessions(id, title, scenario, started_at, status) VALUES(?,?,?,?,?)",
                (sid, title or "实时会话", scenario, stamp, "active"),
            )
            self.conn.execute(
                "INSERT INTO working_memory(session_id, data, updated_at) VALUES(?,?,?)",
                (sid, json.dumps(empty_working(), ensure_ascii=False), stamp),
            )
            self.set_meta("current_session_id", sid)
            self.conn.commit()
        return self.get_session(sid)

    def ensure_session(self, title: str = "实时会话") -> dict:
        with self.lock:
            sid = self.get_meta("current_session_id")
            if sid:
                row = self.conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
                if row and row["status"] == "active":
                    return dict(row)
            return self.create_session(title)

    def get_session(self, session_id: str | None = None) -> dict | None:
        with self.lock:
            sid = session_id or self.get_meta("current_session_id")
            if not sid:
                return None
            row = self.conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
            return dict(row) if row else None

    def list_sessions(self, limit: int = 12) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM sessions ORDER BY rowid DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [dict(row) for row in rows]

    # --------------------------------------------------------------- working
    def get_working(self, session_id: str) -> dict:
        with self.lock:
            row = self.conn.execute(
                "SELECT data FROM working_memory WHERE session_id=?", (session_id,)
            ).fetchone()
            if not row:
                data = empty_working()
                self.save_working(session_id, data)
                return data
            data = loads(row["data"], empty_working())
            base = empty_working()
            for key, value in base.items():
                data.setdefault(key, value)
            for key, value in base["focus"].items():
                data["focus"].setdefault(key, value)
            return data

    def save_working(self, session_id: str, data: dict) -> dict:
        data["updated_at"] = now_iso()
        with self.lock:
            self.conn.execute(
                "INSERT INTO working_memory(session_id, data, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(session_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                (session_id, json.dumps(data, ensure_ascii=False), data["updated_at"]),
            )
            self.conn.commit()
        return data

    # --------------------------------------------------------------- memories
    def _seed_if_needed(self) -> None:
        if self.get_meta("seeded_v1") == "1":
            return
        count = self.conn.execute("SELECT COUNT(*) AS n FROM memories").fetchone()["n"]
        if count == 0:
            texts = [m["content"] + " " + m["key"] + " " + " ".join(m["tags"]) for m in SEED_MEMORIES]
            vectors = self._embed_texts(texts)
            signature = self._embedding_signature()
            dimension = len(vectors[0]) if vectors else int(getattr(self.embedder, "dimension", 0) or 0)
            stamp = now_iso()
            for item, vector in zip(SEED_MEMORIES, vectors):
                cursor = self.conn.execute(
                    "INSERT INTO memories(type,key,content,tags,importance,confidence,strength,source,"
                    "created_at,updated_at,embedding,embedding_signature,embedding_dim) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        item["type"], item["key"], item["content"],
                        json.dumps(item["tags"], ensure_ascii=False),
                        item["importance"], item["confidence"], 1.0, "示例种子",
                        stamp, stamp, pack_vector(vector), signature, dimension,
                    ),
                )
                self.conn.execute(
                    "INSERT INTO memory_ops(ts,action,memory_id,memory_type,memory_key,before_json,"
                    "after_json,reason,session_id,trace_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (stamp, "seed", cursor.lastrowid, item["type"], item["key"], None,
                     json.dumps({**item, "id": cursor.lastrowid}, ensure_ascii=False),
                     "首次启动时导入的跨会话示例记忆", None, None),
                )
            self.conn.commit()
        self.set_meta("seeded_v1", "1")

    def _row_to_memory(self, row, include_embedding: bool = False) -> dict:
        item = {
            "id": row["id"],
            "type": row["type"],
            "type_label": MEMORY_TYPE_LABELS.get(row["type"], row["type"]),
            "key": row["key"],
            "content": row["content"],
            "tags": loads(row["tags"], []),
            "importance": float(row["importance"]),
            "confidence": float(row["confidence"]),
            "strength": float(row["strength"]),
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "last_accessed_at": row["last_accessed_at"],
            "access_count": int(row["access_count"] or 0),
            "status": row["status"],
        }
        if include_embedding:
            item["embedding"] = unpack_vector(row["embedding"])
            item["embedding_signature"] = row["embedding_signature"] if "embedding_signature" in row.keys() else ""
            item["embedding_dim"] = int(row["embedding_dim"] or 0) if "embedding_dim" in row.keys() else len(item["embedding"])
        return item

    def get_memory(self, memory_id: int, include_embedding: bool = False) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM memories WHERE id=?", (int(memory_id),)).fetchone()
            return self._row_to_memory(row, include_embedding=include_embedding) if row else None

    def _embed(self, *parts: str) -> list[float]:
        text = " ".join(part for part in parts if part)
        return self._embed_texts([text])[0]

    def _vector_signature(self) -> str:
        return self._embedding_signature()

    def _content_embedding(self, type_: str, key: str, content: str, tags: list[str]) -> list[float]:
        return self._embed(content, key, " ".join(tags), type_)

    def _log_op(self, action: str, memory_id, memory_type, memory_key, before, after,
                reason: str, session_id: str | None, trace_id: str | None) -> None:
        self.conn.execute(
            "INSERT INTO memory_ops(ts,action,memory_id,memory_type,memory_key,before_json,"
            "after_json,reason,session_id,trace_id) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                now_iso(), action, memory_id, memory_type, memory_key,
                json.dumps(before, ensure_ascii=False) if before is not None else None,
                json.dumps(after, ensure_ascii=False) if after is not None else None,
                reason or "", session_id, trace_id,
            ),
        )

    @staticmethod
    def _make_key(type_: str, content: str) -> str:
        digest = hashlib.blake2b(content.encode("utf-8"), digest_size=4).hexdigest()
        return f"{type_}_{digest}"

    def _validate_memory_fields(self, data: dict, partial: bool = False) -> dict:
        out: dict = {}
        if not partial or "type" in data:
            type_ = str(data.get("type", "semantic")).strip().lower()
            if type_ not in MEMORY_TYPES:
                raise ValueError("记忆类型必须是 semantic、episodic 或 procedural")
            out["type"] = type_
        if not partial or "content" in data:
            content = str(data.get("content", "")).strip()
            if not content:
                raise ValueError("记忆内容不能为空")
            if len(content) > 1000:
                raise ValueError("记忆内容不能超过 1000 字")
            out["content"] = content
        if "key" in data:
            out["key"] = str(data.get("key") or "").strip()[:80]
        if "tags" in data:
            tags = data.get("tags") or []
            if isinstance(tags, str):
                tags = [part.strip() for part in tags.replace("，", ",").split(",")]
            if not isinstance(tags, list):
                raise ValueError("tags 必须是字符串数组")
            cleaned = []
            for tag in tags:
                text = str(tag).strip()[:24]
                if text and text not in cleaned:
                    cleaned.append(text)
            out["tags"] = cleaned[:12]
        for name, fallback in (("importance", 0.65), ("confidence", 0.75)):
            if name in data:
                out[name] = round(clamp(data.get(name), 0.0, 1.0, fallback), 3)
        return out

    def create_memory(self, data: dict, session_id: str | None = None, source: str = "manual",
                      reason: str = "手动新增", trace_id: str | None = None,
                      action: str = "create") -> dict:
        fields = self._validate_memory_fields(data, partial=False)
        type_ = fields["type"]
        content = fields["content"]
        key = fields.get("key") or self._make_key(type_, content)
        tags = fields.get("tags", [])
        importance = fields.get("importance", 0.65)
        confidence = fields.get("confidence", 0.75)
        stamp = now_iso()
        vector = self._content_embedding(type_, key, content, tags)
        with self.lock:
            existing = self.conn.execute(
                "SELECT id FROM memories WHERE type=? AND key=? AND status='active'", (type_, key)
            ).fetchone()
            if existing:
                raise ValueError(f"同类型下已存在 key 为“{key}”的记忆，请直接编辑或更换 key")
            cursor = self.conn.execute(
                "INSERT INTO memories(type,key,content,tags,importance,confidence,strength,source,"
                "created_at,updated_at,embedding,embedding_signature,embedding_dim) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    type_, key, content, json.dumps(tags, ensure_ascii=False), importance,
                    confidence, 1.0, source, stamp, stamp, pack_vector(vector),
                    self._embedding_signature(), len(vector),
                ),
            )
            memory = self.get_memory(cursor.lastrowid)
            self._log_op(action, memory["id"], type_, key, None, memory, reason, session_id, trace_id)
            self._store_embedding_meta(commit=False)
            self.conn.commit()
            return memory

    def update_memory(self, memory_id: int, data: dict, session_id: str | None = None,
                      reason: str = "手动编辑", trace_id: str | None = None) -> dict:
        fields = self._validate_memory_fields(data, partial=True)
        with self.lock:
            before = self.get_memory(memory_id)
            if not before:
                raise KeyError("记忆不存在或已被删除")
            merged = {**before, **fields}
            if not merged["key"]:
                merged["key"] = self._make_key(merged["type"], merged["content"])
            duplicate = self.conn.execute(
                "SELECT id FROM memories WHERE type=? AND key=? AND status='active' AND id<>?",
                (merged["type"], merged["key"], int(memory_id)),
            ).fetchone()
            if duplicate:
                raise ValueError(f"同类型下已存在 key 为“{merged['key']}”的记忆")
            vector = self._content_embedding(merged["type"], merged["key"], merged["content"], merged["tags"])
            stamp = now_iso()
            self.conn.execute(
                "UPDATE memories SET type=?, key=?, content=?, tags=?, importance=?, confidence=?, "
                "updated_at=?, embedding=?, embedding_signature=?, embedding_dim=? WHERE id=?",
                (
                    merged["type"], merged["key"], merged["content"],
                    json.dumps(merged["tags"], ensure_ascii=False), merged["importance"],
                    merged["confidence"], stamp, pack_vector(vector), self._embedding_signature(),
                    len(vector), int(memory_id),
                ),
            )
            after = self.get_memory(memory_id)
            self._log_op("update", memory_id, after["type"], after["key"], before, after,
                         reason, session_id, trace_id)
            self._store_embedding_meta(commit=False)
            self.conn.commit()
            return after

    def delete_memory(self, memory_id: int, session_id: str | None = None,
                      reason: str = "手动删除") -> dict:
        with self.lock:
            before = self.get_memory(memory_id)
            if not before:
                raise KeyError("记忆不存在或已被删除")
            self.conn.execute("DELETE FROM memories WHERE id=?", (int(memory_id),))
            self._log_op("delete", memory_id, before["type"], before["key"], before, None,
                         reason, session_id, None)
            self.conn.commit()
            return before

    def upsert_operation(self, op: dict, session_id: str | None, source: str = "offline",
                         trace_id: str | None = None) -> dict:
        if not isinstance(op, dict):
            raise ValueError("记忆操作必须是对象")
        action = str(op.get("action", "upsert")).lower()
        if action in {"forget", "delete"}:
            type_ = str(op.get("type", "semantic")).lower()
            key = str(op.get("key") or "").strip()
            with self.lock:
                row = self.conn.execute(
                    "SELECT id FROM memories WHERE type=? AND key=? AND status='active'", (type_, key)
                ).fetchone()
                if not row:
                    return {"action": "noop", "reason": "未找到待遗忘的记忆"}
                removed = self.delete_memory(row["id"], session_id, reason=op.get("reason") or "离线遗忘")
                return {"action": "delete", "memory": None, "before": removed,
                        "reason": op.get("reason") or "离线遗忘"}
        fields = self._validate_memory_fields(op, partial=False)
        fields.setdefault("tags", [])
        fields.setdefault("importance", 0.65)
        fields.setdefault("confidence", 0.75)
        type_ = fields["type"]
        key = fields.get("key") or self._make_key(type_, fields["content"])
        fields["key"] = key
        reason = str(op.get("reason") or "离线记忆整理")
        vector = self._content_embedding(type_, key, fields["content"], fields["tags"])
        with self.lock:
            row = self.conn.execute(
                "SELECT * FROM memories WHERE type=? AND key=? AND status='active'", (type_, key)
            ).fetchone()
            if row is None:
                threshold = float(self.vector_config.get("dedupe_threshold", 0.94))
                signature = self._embedding_signature()
                for candidate in self.conn.execute(
                    "SELECT * FROM memories WHERE type=? AND status='active'", (type_,)
                ).fetchall():
                    if (candidate["embedding_signature"] or "") != signature:
                        continue
                    candidate_vec = unpack_vector(candidate["embedding"])
                    if candidate_vec and len(candidate_vec) == len(vector) and cosine(candidate_vec, vector) >= threshold:
                        row = candidate
                        break
            if row is None:
                memory = self.create_memory(fields, session_id=session_id, source=source,
                                            reason=reason, trace_id=trace_id, action="create")
                return {"action": "create", "memory": memory, "before": None, "reason": reason}
            before = self._row_to_memory(row)
            same_content = before["content"].strip() == fields["content"].strip()
            merged = {
                "type": type_,
                "key": before["key"],
                "content": before["content"] if same_content else fields["content"],
                "tags": list(dict.fromkeys(before["tags"] + fields["tags"]))[:12],
                "importance": max(before["importance"], fields["importance"]),
                "confidence": max(before["confidence"], fields["confidence"]) if same_content else fields["confidence"],
            }
            if same_content:
                stamp = now_iso()
                self.conn.execute(
                    "UPDATE memories SET tags=?, importance=?, confidence=?, updated_at=? WHERE id=?",
                    (json.dumps(merged["tags"], ensure_ascii=False), merged["importance"],
                     merged["confidence"], stamp, before["id"]),
                )
                after = self.get_memory(before["id"])
                self._log_op("reinforce", before["id"], type_, before["key"], before, after,
                             reason, session_id, trace_id)
                self.conn.commit()
                return {"action": "reinforce", "memory": after, "before": before, "reason": reason}
            after = self.update_memory(before["id"], merged, session_id=session_id,
                                       reason=reason, trace_id=trace_id)
            return {"action": "update", "memory": after, "before": before, "reason": reason}

    def get_memories(self, type_: str | None = None, q: str | None = None,
                     limit: int = 200, include_archived: bool = False) -> list[dict]:
        query = (q or "").strip()
        if query:
            return self.search_memories(query, top_k=limit, type_=type_)
        with self.lock:
            where = ["1=1"]
            params: list = []
            if not include_archived:
                where.append("status='active'")
            if type_ in MEMORY_TYPES:
                where.append("type=?")
                params.append(type_)
            sql = f"SELECT * FROM memories WHERE {' AND '.join(where)} ORDER BY updated_at DESC, id DESC LIMIT ?"
            rows = self.conn.execute(sql, (*params, int(limit))).fetchall()
            return [self._row_to_memory(row) for row in rows]

    def search_memories(self, query: str, top_k: int | None = None, type_: str | None = None,
                        min_score: float | None = None, min_cosine: float | None = None,
                        record_access: bool = True) -> list[dict]:
        """Hybrid retrieval over the signature-checked local vector index.

        score = semantic_weight * cosine
              + importance_weight * importance * confidence
              + recency_weight * exp(-age_days / half_life_days)

        A non-empty query must satisfy both ``cosine >= min_cosine`` and
        ``score >= min_score``; otherwise high-importance but unrelated memories
        could leak into the prompt.
        """
        query = str(query or "").strip()
        top_k = max(1, min(100, int(top_k if top_k is not None else self.retrieval.get("top_k", 4))))
        if type_ not in MEMORY_TYPES:
            type_ = None
        min_score = float(self.retrieval.get("min_score", 0.22) if min_score is None else min_score)
        min_cosine = float(self.retrieval.get("min_cosine", 0.09) if min_cosine is None else min_cosine)
        weights = self.retrieval.get("weights") or DEFAULT_RETRIEVAL["weights"]
        w_sem = float(weights.get("semantic", 0.72))
        w_imp = float(weights.get("importance", 0.18))
        w_rec = float(weights.get("recency", 0.10))
        half_life = float(self.retrieval.get("recency_half_life_days", 45) or 45)
        signature = self._embedding_signature()
        with self.lock:
            where = ["status='active'"]
            params: list = []
            if type_:
                where.append("type=?")
                params.append(type_)
            rows = self.conn.execute(
                f"SELECT * FROM memories WHERE {' AND '.join(where)} ORDER BY id ASC", tuple(params)
            ).fetchall()
            if not rows:
                return []
            # Embed the query first so a changed service dimension is detected
            # before any cosine is computed, then repair the index once.
            instruction = getattr(self.embedder, "query_instruction", "")
            query_text = f"Instruct: {instruction}\nQuery:{query}" if instruction else query
            query_vec = self._embed_texts([query_text])[0] if query else []
            if query:
                stats = self.vector_index.statistics(signature, len(query_vec))
                if stats["mismatched_vectors"]:
                    self.reindex_all("检索前发现向量空间不一致，自动重建索引")
            cos_map = self.vector_index.cosine_map(query_vec, signature) if query else {}
            now = datetime.now().astimezone()
            scored = []
            for row in rows:
                memory_id = int(row["id"])
                if query and memory_id not in cos_map:
                    continue
                memory = self._row_to_memory(row)
                cos = cos_map.get(memory_id, 0.0) if query else 0.0
                updated = parse_iso(memory["updated_at"])
                days = max(0.0, (now - updated).total_seconds() / 86400) if updated else 0.0
                recency = math.exp(-days / half_life) if half_life > 0 else 1.0
                if query:
                    score = w_sem * cos + w_imp * memory["importance"] * memory["confidence"] + w_rec * recency
                    if cos < min_cosine or score < min_score:
                        continue
                else:
                    score = memory["importance"] * memory["confidence"] + 0.1 * recency
                memory["score"] = round(score, 4)
                memory["search_score"] = memory["score"]
                memory["cosine"] = round(cos, 4)
                scored.append(memory)
            scored.sort(key=lambda item: item["score"], reverse=True)
            selected = scored[:top_k]
            if record_access and selected:
                stamp = now_iso()
                for memory in selected:
                    self.conn.execute(
                        "UPDATE memories SET access_count=access_count+1, last_accessed_at=?, "
                        "strength=MAX(strength, 0.65) WHERE id=?",
                        (stamp, memory["id"]),
                    )
                    memory["access_count"] += 1
                    memory["last_accessed_at"] = stamp
                    memory["strength"] = max(float(memory.get("strength", 1.0)), 0.65)
                self.conn.commit()
            return selected

    def index_status(self) -> dict:
        signature = self._embedding_signature()
        dimension = self._effective_dimension()
        stats = self.vector_index.statistics(signature, dimension)
        embedding_meta = self.embedder.meta() if hasattr(self.embedder, "meta") else {
            "provider": getattr(self.embedder, "provider", "unknown"),
            "model": getattr(self.embedder, "model", "unknown"),
            "dimension": dimension,
            "signature": signature,
            "endpoint": getattr(self.embedder, "endpoint", ""),
        }
        if not embedding_meta.get("dimension"):
            embedding_meta["dimension"] = dimension
        return {
            **stats,
            "signature": signature,
            "dimension": dimension,
            "space_ready": int(stats["mismatched_vectors"]) == 0,
            "embedding": embedding_meta,
            "last_reindex": loads(self.get_meta("last_reindex"), None),
            "indexed_at": self.get_meta("embedding_indexed_at"),
        }

    def apply_maintenance(self, now: datetime | None = None, session_id: str | None = None,
                          trace_id: str | None = None) -> dict:
        """Decay unused memories and archive clearly stale, low-value ones."""
        cfg = self.maintenance_config
        if not cfg.get("enabled", True):
            return {"enabled": False, "decayed": 0, "archived": [], "archived_count": 0}
        now = now or datetime.now().astimezone()
        if now.tzinfo is None:
            now = now.astimezone()
        half_life = max(1.0, float(cfg.get("half_life_days", 90)))
        archive_below = float(cfg.get("archive_below", 0.12))
        min_age_days = float(cfg.get("archive_min_age_days", 120))
        with self.lock:
            last = parse_iso(self.get_meta("last_maintenance_at")) or now
            if last.tzinfo is None:
                last = last.astimezone()
            elapsed_days = max(0.0, (now - last).total_seconds() / 86400)
            decay_factor = math.exp(-elapsed_days / half_life) if elapsed_days > 0 else 1.0
            rows = self.conn.execute("SELECT * FROM memories WHERE status='active'").fetchall()
            decayed = 0
            archived: list[int] = []
            for row in rows:
                memory = self._row_to_memory(row)
                old_strength = float(memory["strength"])
                new_strength = old_strength * decay_factor if elapsed_days > 0 else old_strength
                reference = parse_iso(memory["last_accessed_at"]) or parse_iso(memory["updated_at"])
                if reference and reference.tzinfo is None:
                    reference = reference.astimezone()
                age_days = (now - reference).total_seconds() / 86400 if reference else 0.0
                should_archive = (
                    new_strength < archive_below
                    and age_days >= min_age_days
                    and memory["access_count"] == 0
                    and memory["importance"] < 0.65
                )
                if should_archive:
                    self.conn.execute(
                        "UPDATE memories SET strength=?, status='archived', updated_at=? WHERE id=?",
                        (round(new_strength, 4), now_iso(), memory["id"]),
                    )
                    after = {**memory, "strength": round(new_strength, 4), "status": "archived"}
                    self._log_op(
                        "archive", memory["id"], memory["type"], memory["key"], memory, after,
                        f"维护衰减：strength<{archive_below} 且超过 {int(min_age_days)} 天未召回",
                        session_id, trace_id,
                    )
                    archived.append(memory["id"])
                elif elapsed_days > 0 and abs(new_strength - old_strength) > 1e-6:
                    self.conn.execute(
                        "UPDATE memories SET strength=? WHERE id=?",
                        (round(new_strength, 4), memory["id"]),
                    )
                    decayed += 1
            summary = {
                "enabled": True,
                "elapsed_days": round(elapsed_days, 3),
                "decayed": decayed,
                "archived": archived,
                "archived_count": len(archived),
                "ts": now.isoformat(timespec="seconds"),
            }
            self.conn.execute(
                "INSERT INTO meta(key,value) VALUES('last_maintenance_at', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (summary["ts"],),
            )
            if elapsed_days > 0 or archived:
                self.conn.execute(
                    "INSERT INTO meta(key,value) VALUES('last_maintenance', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (json.dumps(summary, ensure_ascii=False),),
                )
            self.conn.commit()
            return summary

    def list_memory_ops(self, limit: int = 30) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM memory_ops ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            items = []
            for row in rows:
                item = dict(row)
                item["before"] = loads(row["before_json"], None)
                item["after"] = loads(row["after_json"], None)
                for key in ("before_json", "after_json"):
                    item.pop(key, None)
                items.append(item)
            return items

    # --------------------------------------------------------- events / turns
    def add_perception(self, session_id: str, source: str, kind: str, label: str,
                       payload: dict | None = None) -> dict:
        stamp = now_iso()
        with self.lock:
            cursor = self.conn.execute(
                "INSERT INTO perception_events(session_id,ts,source,kind,label,payload_json) VALUES(?,?,?,?,?,?)",
                (session_id, stamp, source, kind, label, json.dumps(payload or {}, ensure_ascii=False)),
            )
            self.conn.commit()
            event_id = cursor.lastrowid
        return {
            "id": event_id, "session_id": session_id, "ts": stamp, "source": source,
            "kind": kind, "label": label, "payload": payload or {}, "outcome": None,
        }

    def set_event_outcome(self, event_id: int, outcome: dict) -> None:
        with self.lock:
            self.conn.execute(
                "UPDATE perception_events SET outcome_json=? WHERE id=?",
                (json.dumps(outcome, ensure_ascii=False), int(event_id)),
            )
            self.conn.commit()

    def list_perceptions(self, session_id: str, limit: int = 40) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM perception_events WHERE session_id=? ORDER BY id DESC LIMIT ?",
                (session_id, int(limit)),
            ).fetchall()
            items = []
            for row in reversed(rows):
                items.append({
                    "id": row["id"], "session_id": row["session_id"], "ts": row["ts"],
                    "source": row["source"], "kind": row["kind"], "label": row["label"],
                    "payload": loads(row["payload_json"], {}),
                    "outcome": loads(row["outcome_json"], None),
                })
            return items

    def add_turn(self, turn_id: str, session_id: str, role: str, text: str,
                 kind: str = "dialogue", meta: dict | None = None, ts: str | None = None) -> dict:
        stamp = ts or now_iso()
        with self.lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO turns(id,session_id,ts,role,text,kind,meta_json) VALUES(?,?,?,?,?,?,?)",
                (turn_id, session_id, stamp, role, text, kind, json.dumps(meta or {}, ensure_ascii=False)),
            )
            self.conn.commit()
        return {"id": turn_id, "session_id": session_id, "ts": stamp, "role": role,
                "text": text, "kind": kind, "meta": meta or {}}

    def get_turns(self, session_id: str, limit: int = 80) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM (SELECT rowid AS _rowid, * FROM turns WHERE session_id=? "
                "ORDER BY rowid DESC LIMIT ?) ORDER BY _rowid ASC",
                (session_id, int(limit)),
            ).fetchall()
            return [
                {
                    "id": row["id"], "session_id": row["session_id"], "ts": row["ts"],
                    "role": row["role"], "text": row["text"], "kind": row["kind"],
                    "meta": loads(row["meta_json"], {}),
                }
                for row in rows
            ]

    # ----------------------------------------------------------------- traces
    def save_trace(self, trace: dict) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO traces(id,ts,kind,mode,adapter,model,endpoint,status,latency_ms,ttft_ms,"
                "request_json,response_json,meta_json,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET status=excluded.status, latency_ms=excluded.latency_ms, "
                "ttft_ms=excluded.ttft_ms, response_json=excluded.response_json, "
                "meta_json=excluded.meta_json, error=excluded.error",
                (
                    trace["id"], trace["ts"], trace["kind"], trace["mode"], trace.get("adapter"),
                    trace.get("model"), trace.get("endpoint"), trace["status"],
                    trace.get("latency_ms"), trace.get("ttft_ms"),
                    json.dumps(trace.get("request") or {}, ensure_ascii=False),
                    json.dumps(trace.get("response") or {}, ensure_ascii=False),
                    json.dumps(trace.get("meta") or {}, ensure_ascii=False),
                    trace.get("error"),
                ),
            )
            self.conn.commit()

    def _row_to_trace(self, row, full: bool = False) -> dict:
        item = {
            "id": row["id"], "ts": row["ts"], "kind": row["kind"], "mode": row["mode"],
            "adapter": row["adapter"], "model": row["model"], "endpoint": row["endpoint"],
            "status": row["status"], "latency_ms": row["latency_ms"], "ttft_ms": row["ttft_ms"],
            "error": row["error"], "meta": loads(row["meta_json"], {}),
        }
        if full:
            item["request"] = loads(row["request_json"], {})
            item["response"] = loads(row["response_json"], {})
        return item

    def get_trace(self, trace_id: str) -> dict | None:
        with self.lock:
            row = self.conn.execute("SELECT * FROM traces WHERE id=?", (trace_id,)).fetchone()
            return self._row_to_trace(row, full=True) if row else None

    def list_traces(self, limit: int = 40, kind: str | None = None) -> list[dict]:
        with self.lock:
            if kind in {"realtime", "offline"}:
                rows = self.conn.execute(
                    "SELECT * FROM traces WHERE kind=? ORDER BY rowid DESC LIMIT ?",
                    (kind, int(limit)),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM traces ORDER BY rowid DESC LIMIT ?", (int(limit),)
                ).fetchall()
            return [self._row_to_trace(row, full=False) for row in rows]

    # ------------------------------------------------------------------- feed
    def add_feed(self, session_id: str, type_: str, payload: dict) -> dict:
        stamp = now_iso()
        with self.lock:
            cursor = self.conn.execute(
                "INSERT INTO feed(session_id,ts,type,payload_json) VALUES(?,?,?,?)",
                (session_id, stamp, type_, json.dumps(payload, ensure_ascii=False)),
            )
            feed_id = cursor.lastrowid
            if feed_id > 3200 and feed_id % 200 == 0:
                self.conn.execute("DELETE FROM feed WHERE id < ?", (feed_id - 1600,))
            self.conn.commit()
        return {"seq": feed_id, "session_id": session_id, "ts": stamp, "type": type_, "data": payload}

    def get_feed(self, after: int = 0, limit: int = 200) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM feed WHERE id>? ORDER BY id ASC LIMIT ?",
                (max(0, int(after)), max(1, min(1000, int(limit)))),
            ).fetchall()
            return [
                {"seq": row["id"], "session_id": row["session_id"], "ts": row["ts"],
                 "type": row["type"], "data": loads(row["payload_json"], {})}
                for row in rows
            ]

    def last_feed_seq(self) -> int:
        with self.lock:
            row = self.conn.execute("SELECT COALESCE(MAX(id), 0) AS seq FROM feed").fetchone()
            return int(row["seq"])

    # ------------------------------------------------------------------ stats
    def stats(self, session_id: str) -> dict:
        with self.lock:
            mem_counts = {key: 0 for key in MEMORY_TYPES}
            for row in self.conn.execute(
                "SELECT type, COUNT(*) AS n FROM memories WHERE status='active' GROUP BY type"
            ).fetchall():
                mem_counts[row["type"]] = int(row["n"])
            call_counts = {"realtime": 0, "offline": 0, "errors": 0}
            for row in self.conn.execute(
                "SELECT kind, COUNT(*) AS n, SUM(CASE WHEN status='error' THEN 1 ELSE 0 END) AS errs "
                "FROM traces GROUP BY kind"
            ).fetchall():
                if row["kind"] in call_counts:
                    call_counts[row["kind"]] = int(row["n"])
                call_counts["errors"] += int(row["errs"] or 0)
            turn_counts: dict[str, int] = {}
            for row in self.conn.execute(
                "SELECT type, COUNT(*) AS n FROM feed WHERE session_id=? GROUP BY type",
                (session_id,),
            ).fetchall():
                turn_counts[row["type"]] = int(row["n"])
            session_turns = self.conn.execute(
                "SELECT COUNT(*) AS n FROM turns WHERE session_id=?", (session_id,)
            ).fetchone()["n"]
            cancelled = self.conn.execute(
                "SELECT COUNT(*) AS n FROM feed WHERE session_id=? AND type='turn.done' "
                "AND json_extract(payload_json, '$.outcome')='cancelled'",
                (session_id,),
            ).fetchone()["n"]
            return {
                "memories": {**mem_counts, "total": sum(mem_counts.values())},
                "calls": {**call_counts, "total": call_counts["realtime"] + call_counts["offline"]},
                "turns": {
                    "total": int(session_turns),
                    "fired": turn_counts.get("trigger.fired", 0),
                    "suppressed": turn_counts.get("decision.suppressed", 0),
                    "listen": turn_counts.get("model.listen", 0),
                    "cancelled": int(cancelled or 0),
                },
            }

    # ------------------------------------------------------------------ reset
    def close(self) -> None:
        with self.lock:
            try:
                self.conn.close()
            except Exception:
                pass

    def reset(self, seed: bool = True) -> dict:
        with self.lock:
            for table in ("feed", "traces", "turns", "perception_events", "memory_ops",
                          "memories", "working_memory", "sessions", "meta"):
                self.conn.execute(f"DELETE FROM {table}")
            self.conn.execute("DELETE FROM sqlite_sequence")
            self.conn.commit()
            self.set_meta("identity_migrated_v2", "1")
            self.set_meta("client_data_cleaned_v1", "1")
            if seed:
                self._seed_if_needed()
            self.ensure_embedding_space()
            self.set_meta("last_maintenance_at", now_iso())
        return self.create_session("演示会话")
