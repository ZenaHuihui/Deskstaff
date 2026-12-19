"""SQLite-backed local vector index for long-term memory.

The relational ``memories`` table owns memory content, importance, audit
fields, etc. Vector persistence and cosine search are isolated in this module
(columns ``embedding``, ``embedding_signature`` and ``embedding_dim`` in the
same SQLite database). Every vector is tagged with the embedding-space
signature that produced it, which prevents accidental similarity comparisons
between vectors from different embedding models or dimensions.
"""
from __future__ import annotations

import array
from typing import Iterable

from .embeddings import cosine

DEFAULT_SIMILARITY = "cosine"


def pack_vector(vector: list[float] | None) -> bytes | None:
    if vector is None:
        return None
    return array.array("f", [float(v) for v in vector]).tobytes()


def unpack_vector(blob: bytes | None) -> list[float]:
    if not blob:
        return []
    arr = array.array("f")
    arr.frombytes(blob)
    return arr.tolist()


class LocalVectorIndex:
    """Shape-agnostic local vector index using exact cosine search."""

    provider = "sqlite_local"
    similarity = DEFAULT_SIMILARITY

    def __init__(self, conn):
        self.conn = conn

    def ensure_schema(self) -> None:
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(memories)").fetchall()}
        if "embedding_signature" not in columns:
            self.conn.execute("ALTER TABLE memories ADD COLUMN embedding_signature TEXT NOT NULL DEFAULT ''")
        if "embedding_dim" not in columns:
            self.conn.execute("ALTER TABLE memories ADD COLUMN embedding_dim INTEGER NOT NULL DEFAULT 0")
        self.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_memories_vector_space "
            "ON memories(status, embedding_signature)"
        )
        self.conn.commit()

    def upsert(self, memory_id: int, vector: list[float], signature: str) -> None:
        self.conn.execute(
            "UPDATE memories SET embedding=?, embedding_signature=?, embedding_dim=? WHERE id=?",
            (pack_vector(vector), signature, len(vector), int(memory_id)),
        )

    def clear_vectors(self) -> None:
        self.conn.execute("UPDATE memories SET embedding=NULL, embedding_signature='', embedding_dim=0")

    def statistics(self, signature: str, expected_dimension: int = 0) -> dict:
        total = self.conn.execute("SELECT COUNT(*) AS n FROM memories").fetchone()["n"]
        active = self.conn.execute("SELECT COUNT(*) AS n FROM memories WHERE status='active'").fetchone()["n"]
        archived = int(total) - int(active)
        indexed = self.conn.execute(
            "SELECT COUNT(*) AS n FROM memories WHERE status='active' AND embedding IS NOT NULL "
            "AND embedding_signature=? AND (?=0 OR embedding_dim=?)",
            (signature, int(expected_dimension), int(expected_dimension)),
        ).fetchone()["n"]
        mismatched = self.conn.execute(
            "SELECT COUNT(*) AS n FROM memories WHERE status='active' AND (embedding IS NULL "
            "OR embedding_signature<>? OR (?<>0 AND embedding_dim<>?))",
            (signature, int(expected_dimension), int(expected_dimension)),
        ).fetchone()["n"]
        dimensions: dict[str, int] = {}
        for row in self.conn.execute(
            "SELECT embedding_dim, COUNT(*) AS n FROM memories WHERE embedding IS NOT NULL GROUP BY embedding_dim"
        ).fetchall():
            dimensions[str(row["embedding_dim"])] = int(row["n"])
        return {
            "provider": self.provider,
            "similarity": self.similarity,
            "total_memories": int(total),
            "active_memories": int(active),
            "archived_memories": archived,
            "indexed_vectors": int(indexed),
            "mismatched_vectors": int(mismatched),
            "dimensions": dimensions,
        }

    def cosine_map(self, query_vector: list[float], signature: str) -> dict[int, float]:
        """Return {memory_id: cosine} for active vectors in the same space."""
        if not query_vector:
            return {}
        rows = self.conn.execute(
            "SELECT id, embedding, embedding_dim FROM memories "
            "WHERE status='active' AND embedding IS NOT NULL AND embedding_signature=?",
            (signature,),
        ).fetchall()
        result: dict[int, float] = {}
        for row in rows:
            if int(row["embedding_dim"] or 0) not in {0, len(query_vector)}:
                continue
            vector = unpack_vector(row["embedding"])
            if len(vector) != len(query_vector):
                continue
            result[int(row["id"])] = cosine(query_vector, vector)
        return result

    def backfill_legacy_signature(self, signature: str, dimension: int) -> int:
        """Tag pre-signature rows when their blob length already matches.

        Older versions stored vectors without ``embedding_signature``. Backfill
        is only safe when the blob length matches the current embedder exactly;
        otherwise the caller must reindex.
        """
        if dimension <= 0:
            return 0
        rows = self.conn.execute(
            "SELECT id, embedding_dim, length(embedding) AS byte_len FROM memories "
            "WHERE embedding IS NOT NULL AND embedding_signature=''"
        ).fetchall()
        updated = 0
        for row in rows:
            byte_len = int(row["byte_len"] or 0)
            if byte_len % 4 != 0:
                continue
            inferred = int(row["embedding_dim"] or 0) or (byte_len // 4)
            if inferred != int(dimension):
                continue
            self.conn.execute(
                "UPDATE memories SET embedding_signature=?, embedding_dim=? WHERE id=?",
                (signature, int(dimension), int(row["id"])),
            )
            updated += 1
        if updated:
            self.conn.commit()
        return updated

    def vector_rows(self) -> Iterable[dict]:
        rows = self.conn.execute(
            "SELECT id, embedding_signature, embedding_dim, embedding FROM memories ORDER BY id ASC"
        ).fetchall()
        for row in rows:
            yield {
                "id": int(row["id"]),
                "signature": row["embedding_signature"] or "",
                "dimension": int(row["embedding_dim"] or 0),
                "vector": unpack_vector(row["embedding"]),
            }
