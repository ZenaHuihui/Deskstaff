"""Tests for embeddings, long-term memory dedupe, retrieval, and working storage."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from companion.embeddings import HashEmbedding, cosine
from companion.memory import MemoryStore, empty_working

from tests.helpers import make_config


class EmbeddingTests(unittest.TestCase):
    def test_hash_embedding_dimension_normalization_and_determinism(self):
        embedder = HashEmbedding(128)
        a = embedder.embed(["项目方案 PPT 页面逻辑"])[0]
        b = embedder.embed(["项目方案 PPT 页面逻辑"])[0]
        c = embedder.embed(["今天早餐吃什么"])[0]
        self.assertEqual(len(a), 128)
        self.assertAlmostEqual(sum(v * v for v in a), 1.0, places=5)
        self.assertEqual(a, b)
        self.assertGreater(cosine(a, b), 0.999)
        self.assertLess(cosine(a, c), 0.4)


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "memory.db"
        self.store = MemoryStore(self.db_path, HashEmbedding(256), seed=True)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_seed_memories_and_types(self):
        memories = self.store.get_memories()
        self.assertEqual(len(memories), 4)
        self.assertEqual({m["type"] for m in memories}, {"semantic", "episodic", "procedural"})
        self.assertTrue(all(m["source"] == "示例种子" for m in memories))
        ops = self.store.list_memory_ops()
        self.assertEqual(len(ops), 4)
        self.assertTrue(all(op["action"] == "seed" for op in ops))

    def test_semantic_retrieval_prefers_relevant_memory(self):
        results = self.store.search_memories("完善项目方案 PPT，昨天还剩最后两页，准备接着收尾", top_k=3)
        self.assertTrue(results)
        self.assertEqual(results[0]["key"], "ppt_unfinished")
        self.assertGreater(results[0]["score"], 0.3)
        procedural = [m for m in results if m["key"] == "ppt_unfinished"][0]
        self.assertEqual(procedural["access_count"], 1)
        self.assertIsNotNone(procedural["last_accessed_at"])

    def test_irrelevant_query_returns_nothing(self):
        results = self.store.search_memories("火星探测器轨道参数", top_k=4)
        self.assertEqual(results, [])

    def test_create_update_reinforce_delete_with_audit_log(self):
        created = self.store.create_memory({
            "type": "procedural", "key": "meeting_1400", "content": "今天下午两点有项目会。",
            "tags": ["会议", "待办"], "importance": 0.8, "confidence": 0.85,
        }, session_id="s_test", source="manual", reason="test create")
        self.assertEqual(created["key"], "meeting_1400")
        self.assertEqual(created["access_count"], 0)

        # same key + changed content -> update, no new row
        result = self.store.upsert_operation({
            "action": "upsert", "type": "procedural", "key": "meeting_1400",
            "content": "今天下午两点有项目会，会前整理进度与汇报重点。",
            "tags": ["会议"], "importance": 0.9, "confidence": 0.88, "reason": "整理更新",
        }, session_id="s_test", trace_id="tr_offline")
        self.assertEqual(result["action"], "update")
        self.assertEqual(result["memory"]["content"], "今天下午两点有项目会，会前整理进度与汇报重点。")
        self.assertEqual(result["memory"]["importance"], 0.9)
        self.assertEqual(len(self.store.get_memories()), 5)

        # same content again -> reinforce, still no new row
        again = self.store.upsert_operation({
            "action": "upsert", "type": "procedural", "key": "meeting_1400",
            "content": "今天下午两点有项目会，会前整理进度与汇报重点。",
            "tags": ["会议", "重要"], "importance": 0.7, "confidence": 0.7, "reason": "重复整理",
        }, session_id="s_test", trace_id="tr_offline_2")
        self.assertEqual(again["action"], "reinforce")
        self.assertEqual(again["memory"]["importance"], 0.9)  # max keeps stronger value
        self.assertIn("重要", again["memory"]["tags"])
        self.assertEqual(len(self.store.get_memories()), 5)

        edited = self.store.update_memory(created["id"], {"content": "会议改到下午三点。", "tags": ["会议"]},
                                          session_id="s_test", reason="手动编辑")
        self.assertEqual(edited["content"], "会议改到下午三点。")
        self.assertEqual(edited["key"], "meeting_1400")

        removed = self.store.delete_memory(created["id"], session_id="s_test", reason="手动删除")
        self.assertEqual(removed["id"], created["id"])
        self.assertEqual(len(self.store.get_memories()), 4)
        ops = self.store.list_memory_ops(10)
        actions = [op["action"] for op in ops]
        self.assertEqual(actions[0], "delete")
        self.assertIn("update", actions)
        self.assertIn("reinforce", actions)
        self.assertIn("create", actions)

    def test_duplicate_manual_key_rejected(self):
        with self.assertRaises(ValueError):
            self.store.create_memory({"type": "semantic", "key": "user_reminder_style", "content": "重复 key"})
        with self.assertRaises(ValueError):
            self.store.create_memory({"type": "invalid", "content": "非法类型"})
        with self.assertRaises(ValueError):
            self.store.create_memory({"type": "semantic", "content": "   "})

    def test_forget_operation_deletes_by_key(self):
        result = self.store.upsert_operation({"action": "forget", "type": "semantic", "key": "focus_break_habit",
                                              "reason": "用户要求忘记"}, session_id="s_test")
        self.assertEqual(result["action"], "delete")
        keys = [m["key"] for m in self.store.get_memories()]
        self.assertNotIn("focus_break_habit", keys)

    def test_maintenance_decays_and_archives_stale_low_value_memory(self):
        created = self.store.create_memory({
            "type": "semantic", "key": "stale_note", "content": "这条旧的低价值临时记录应当被遗忘。",
            "importance": 0.4, "confidence": 0.6,
        })
        now = datetime.now().astimezone()
        old = (now - timedelta(days=200)).isoformat(timespec="seconds")
        self.store.conn.execute(
            "UPDATE memories SET strength=0.5, created_at=?, updated_at=?, last_accessed_at=NULL, access_count=0 WHERE id=?",
            (old, old, created["id"]),
        )
        self.store.conn.execute("UPDATE meta SET value=? WHERE key='last_maintenance_at'", (old,))
        self.store.conn.commit()
        result = self.store.apply_maintenance(now=now)
        self.assertEqual(result["archived_count"], 1)
        self.assertIn(created["id"], result["archived"])
        archived = self.store.get_memory(created["id"])
        self.assertEqual(archived["status"], "archived")
        self.assertLess(archived["strength"], 0.12)
        self.assertEqual(self.store.list_memory_ops(1)[0]["action"], "archive")
        status = self.store.index_status()
        self.assertEqual(status["active_memories"], 4)
        self.assertEqual(status["archived_memories"], 1)
        self.assertEqual(status["indexed_vectors"], 4)
        self.assertTrue(status["space_ready"])
        self.assertNotIn(created["id"], [m["id"] for m in self.store.get_memories()])
        self.assertIn(created["id"], [m["id"] for m in self.store.get_memories(include_archived=True)])
        # Running maintenance again immediately is a no-op.
        again = self.store.apply_maintenance(now=now)
        self.assertEqual(again["archived_count"], 0)
        self.assertEqual(again["decayed"], 0)

    def test_vector_index_metadata_is_isolated_by_space_signature(self):
        status = self.store.index_status()
        self.assertEqual(status["provider"], "sqlite_local")
        self.assertEqual(status["similarity"], "cosine")
        self.assertEqual(status["indexed_vectors"], 4)
        self.assertEqual(status["dimension"], 256)
        self.assertTrue(status["space_ready"])
        self.assertEqual(self.store.get_meta("embedding_signature"), "hash:hash-ngram-256")
        # Create/update keep the stored space metadata in sync.
        created = self.store.create_memory({"type": "semantic", "key": "space_note", "content": "向量空间测试记忆。"})
        row = self.store.conn.execute(
            "SELECT embedding_signature, embedding_dim, length(embedding) AS n FROM memories WHERE id=?",
            (created["id"],),
        ).fetchone()
        self.assertEqual(row["embedding_signature"], "hash:hash-ngram-256")
        self.assertEqual(row["embedding_dim"], 256)
        self.assertEqual(row["n"], 256 * 4)
        self.assertEqual(self.store.index_status()["indexed_vectors"], 5)

    def test_search_uses_hybrid_score_and_exposes_components(self):
        results = self.store.search_memories("完善项目方案 PPT，昨天还剩最后两页", top_k=2)
        self.assertTrue(results)
        top = results[0]
        self.assertEqual(top["key"], "ppt_unfinished")
        self.assertIn("score", top)
        self.assertIn("cosine", top)
        self.assertEqual(top["search_score"], top["score"])
        self.assertGreater(top["score"], top["cosine"])
        self.assertGreaterEqual(top["strength"], 0.65)
        # get_memories(q=...) returns the same hybrid ranking as retrieval.
        via_list = self.store.get_memories(q="完善项目方案 PPT，昨天还剩最后两页", limit=2)
        self.assertEqual([m["id"] for m in via_list], [m["id"] for m in results])

    def test_working_memory_roundtrip(self):
        session = self.store.create_session("测试会话")
        wm = self.store.get_working(session["id"])
        self.assertEqual(wm["presence"], "unknown")
        wm["scene"] = "坐在桌前"
        wm["open_loops"].append("整理资料")
        saved = self.store.save_working(session["id"], wm)
        loaded = self.store.get_working(session["id"])
        self.assertEqual(loaded["scene"], "坐在桌前")
        self.assertEqual(loaded["open_loops"], ["整理资料"])
        self.assertEqual(saved["scene"], "坐在桌前")

    def test_reset_clears_everything_and_reseeds(self):
        self.store.create_memory({"type": "semantic", "key": "custom", "content": "自定义记忆"})
        old = self.store.create_session("旧会话")
        self.store.add_turn("turn_1", old["id"], "user", "你好", "dialogue")
        session = self.store.reset(seed=True)
        self.assertEqual(len(self.store.get_memories()), 4)
        self.assertEqual(self.store.get_turns(session["id"]), [])
        self.assertEqual(self.store.get_working(session["id"])["scene"], empty_working()["scene"])
        self.assertIsNone(self.store.get_memory(1000))


if __name__ == "__main__":
    unittest.main()
