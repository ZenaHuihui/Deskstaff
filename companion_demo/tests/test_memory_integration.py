"""Integration tests for the memory backends, vector index, and downstream API.

No real model weights are downloaded. A local stub exposes the same two HTTP
contracts used in production:

* POST /v1/embeddings         (OpenAI-compatible local embedding service)
* POST /v1/chat/completions   (OpenAI-compatible local lightweight extraction model)

The stub returns deterministic semantic vectors so we can verify true
end-to-end wiring: signature change -> automatic reindex -> semantic retrieval
-> prompt injection -> downstream context.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from companion.agent import CompanionService
from companion.config import PROJECT_ROOT
from companion.embeddings import HashEmbedding, OpenAIEmbedding
from companion.memory import MemoryStore
from companion.memory_service import MemoryBackendError
from companion.server import create_server

from tests.helpers import make_config

DIMENSION = 6
SEMANTIC_GROUPS = [
    ["方案", "ppt", "页面", "收尾", "未完成", "项目", "逻辑", "汇报", "页面结构"],
    ["早餐", "早饭", "三明治", "外卖", "吃", "温水"],
    ["休息", "专注", "累", "睡", "活动", "起身"],
    ["提醒", "催促", "偏好", "习惯", "沟通"],
    ["会议", "两点", "竞品", "开会", "对比表"],
]


def semantic_vector(text: str) -> list[float]:
    lowered = str(text or "").lower()
    vector = [0.0] * DIMENSION
    matched = False
    for index, words in enumerate(SEMANTIC_GROUPS):
        for word in words:
            if word in lowered:
                vector[index] += 1.0
                matched = True
    if not matched:
        digest = hashlib.blake2b(lowered.encode("utf-8"), digest_size=8).digest()
        vector[-1] = 1.0 + (int.from_bytes(digest, "big") % 97) / 100.0
    else:
        vector[-1] += 0.001
    norm = sum(v * v for v in vector) ** 0.5
    return [v / norm for v in vector]


class FakeMemoryModelHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    requests: list[dict] = []

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _send_sse(self, raw: str):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        size = 17
        for start in range(0, len(raw), size):
            chunk = {
                "id": "memory-extract-test",
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {"content": raw[start:start + size]}, "finish_reason": None}],
            }
            self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).requests.append({
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "body": body,
        })
        if self.path == "/v1/embeddings":
            inputs = body.get("input")
            if isinstance(inputs, str):
                inputs = [inputs]
            data = [
                {"object": "embedding", "index": index, "embedding": semantic_vector(text)}
                for index, text in enumerate(inputs or [])
            ]
            self._send_json({"object": "list", "model": body.get("model"), "data": data})
            return
        if self.path == "/v1/chat/completions":
            system = str(body["messages"][0]["content"])
            user_content = body["messages"][-1]["content"]
            user_text = user_content if isinstance(user_content, str) else json.dumps(user_content, ensure_ascii=False)
            operations: list[dict] = []
            if "早餐" in user_text or "三明治" in user_text:
                operations.append({
                    "action": "upsert", "type": "semantic", "key": "breakfast_pref",
                    "content": "用户希望早餐简单省事，倾向鸡蛋三明治。",
                    "tags": ["早餐", "偏好"], "importance": 0.72, "confidence": 0.84,
                    "reason": "用户明确表达了早餐偏好",
                })
            if "会议" in user_text or "两点" in user_text:
                operations.append({
                    "action": "upsert", "type": "procedural", "key": "meeting_1400",
                    "content": "今天下午两点有项目会，需要提前准备进度和汇报重点。",
                    "tags": ["会议", "待办"], "importance": 0.8, "confidence": 0.86,
                    "reason": "用户提到下午会议",
                })
            raw = "```json\n" + json.dumps({"operations": operations}, ensure_ascii=False, separators=(",", ":")) + "\n```"
            self._send_sse(raw)
            return
        self.send_error(404)


class FakeMemoryModels:
    """A local HTTP stub standing in for embedding + lightweight extraction models."""

    def __init__(self):
        FakeMemoryModelHandler.requests = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeMemoryModelHandler)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def close(self):
        if getattr(self, "_closed", False):
            return
        self._closed = True
        self.httpd.shutdown()
        self.httpd.server_close()


def memory_overrides(base_url: str) -> dict:
    return {
        "memory": {
            "embedding": {
                "provider": "openai_compatible",
                "base_url": base_url,
                "embed_path": "/embeddings",
                "model": "fake-bge-semantic",
                "api_key": "local-memory-key",
                "dimension": 0,
                "timeout_seconds": 5,
                "batch_size": 2,
            },
            "extraction": {
                "provider": "openai_compatible",
                "base_url": base_url,
                "chat_path": "/chat/completions",
                "model": "fake-qwen-memory-extractor",
                "api_key": "local-extract-key",
                "timeout_seconds": 10,
                "temperature": 0.0,
                "max_tokens": 320,
            },
            "retrieval": {
                "top_k": 3, "min_score": 0.3, "min_cosine": 0.25,
                "weights": {"semantic": 0.72, "importance": 0.18, "recency": 0.10},
            },
        }
    }


class EmbeddingIndexIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "memory.db"
        self.fake = FakeMemoryModels()

    def tearDown(self):
        self.fake.close()
        self.tmp.cleanup()

    def test_switching_from_hash_to_http_embedding_reindexes_and_retrieves_semantically(self):
        # 1) Create a legacy-style database with the zero-download hash embedder.
        legacy = MemoryStore(self.db_path, HashEmbedding(128), seed=True)
        self.assertEqual(legacy.index_status()["indexed_vectors"], 4)
        self.assertEqual(legacy.index_status()["dimension"], 128)
        self.assertEqual(legacy.get_meta("embedding_signature"), "hash:hash-ngram-128")
        legacy.close()

        # 2) Reopen with the OpenAI-compatible HTTP embedder (batched by 2).
        embedder = OpenAIEmbedding({
            "provider": "openai_compatible", "base_url": self.fake.base_url,
            "embed_path": "/embeddings", "model": "fake-bge-semantic", "api_key": "local",
            "dimension": 0, "batch_size": 2, "timeout_seconds": 5,
        })
        reopened = MemoryStore(
            self.db_path, embedder, seed=True,
            retrieval={"min_score": 0.3, "min_cosine": 0.25},
        )
        try:
            status = reopened.index_status()
            self.assertTrue(status["space_ready"])
            self.assertEqual(status["indexed_vectors"], 4)
            self.assertEqual(status["dimension"], DIMENSION)
            self.assertEqual(status["signature"], embedder.signature)
            self.assertEqual(status["last_reindex"]["reindexed"], 4)
            self.assertEqual(status["last_reindex"]["dimension"], DIMENSION)
            self.assertEqual(reopened.get_meta("embedding_signature"), embedder.signature)
            ops = reopened.list_memory_ops(5)
            self.assertEqual(ops[0]["action"], "reindex")
            self.assertEqual(ops[0]["after"]["reindexed"], 4)
            embed_requests = [r for r in FakeMemoryModelHandler.requests if r["path"] == "/v1/embeddings"]
            self.assertEqual(len(embed_requests), 2)  # 4 rows / batch_size 2
            self.assertEqual(embed_requests[0]["authorization"], "Bearer local")
            self.assertEqual(embed_requests[0]["body"]["model"], "fake-bge-semantic")

            # 3) Semantic retrieval: query has no lexical overlap with "早餐/三明治" memory yet still matches by meaning.
            created = reopened.create_memory({
                "type": "semantic", "key": "breakfast_pref_manual",
                "content": "用户早餐喜欢吃简单的鸡蛋三明治。", "importance": 0.7, "confidence": 0.8,
            })
            hits = reopened.search_memories("早饭吃什么好", top_k=3)
            self.assertTrue(hits)
            self.assertEqual(hits[0]["key"], "breakfast_pref_manual")
            self.assertGreater(hits[0]["cosine"], 0.9)
            self.assertGreater(hits[0]["score"], 0.7)
            self.assertEqual(reopened.index_status()["indexed_vectors"], 5)

            # 4) Unrelated query still rejected by semantic/cosine thresholds.
            self.assertEqual(reopened.search_memories("火星探测器轨道参数", top_k=3), [])

            # 5) A mismatched signature is repaired before retrieval, not compared across vector spaces.
            reopened.conn.execute(
                "UPDATE memories SET embedding_signature='other:model', embedding_dim=3 WHERE id=?",
                (created["id"],),
            )
            reopened.conn.commit()
            self.assertFalse(reopened.index_status()["space_ready"])
            hits2 = reopened.search_memories("早饭吃什么好", top_k=3)
            self.assertEqual(hits2[0]["key"], "breakfast_pref_manual")
            self.assertTrue(reopened.index_status()["space_ready"])
            self.assertEqual(reopened.list_memory_ops(1)[0]["action"], "reindex")
        finally:
            reopened.close()

    def test_legacy_rows_without_signature_are_tagged_without_network_when_dimension_matches(self):
        store = MemoryStore(self.db_path, HashEmbedding(256), seed=True)
        store.close()
        conn = sqlite3.connect(str(self.db_path))
        conn.execute("UPDATE memories SET embedding_signature='', embedding_dim=0")
        conn.execute("DELETE FROM meta WHERE key IN ('embedding_signature','embedding_dimension','embedding_indexed_at','embedding_model','embedding_provider')")
        conn.commit()
        conn.close()

        reopened = MemoryStore(self.db_path, HashEmbedding(256), seed=True)
        try:
            status = reopened.index_status()
            self.assertTrue(status["space_ready"])
            self.assertEqual(status["indexed_vectors"], 4)
            self.assertIsNone(status["last_reindex"])
            self.assertEqual(reopened.get_meta("embedding_signature"), "hash:hash-ngram-256")
            self.assertEqual(FakeMemoryModelHandler.requests, [])
        finally:
            reopened.close()

    def test_legacy_placeholder_name_is_migrated_in_seed_and_history(self):
        # Simulate data created by an older build: old placeholder wording, no identity migration flag.
        store = MemoryStore(self.db_path, HashEmbedding(256), seed=True)
        legacy_name = "小\u6816"
        store.conn.execute(
            "UPDATE memories SET content=REPLACE(content, '和助手一起', ?) WHERE key='yesterday_review'",
            ("和" + legacy_name + "一起",),
        )
        store.conn.execute("DELETE FROM meta WHERE key='identity_migrated_v2'")
        store.conn.commit()
        store.close()

        reopened = MemoryStore(self.db_path, HashEmbedding(256), seed=True)
        try:
            memory = next(m for m in reopened.get_memories() if m["key"] == "yesterday_review")
            self.assertNotIn(legacy_name, memory["content"])
            self.assertIn("和助手一起", memory["content"])
            self.assertEqual(reopened.get_meta("identity_migrated_v2"), "1")
            self.assertTrue(reopened.index_status()["space_ready"])
            self.assertEqual(reopened.index_status()["indexed_vectors"], 4)
        finally:
            reopened.close()


class DedicatedMemoryModelIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "agent.db"
        self.fake = FakeMemoryModels()
        self.config = make_config(self.db_path, overrides=memory_overrides(self.fake.base_url))
        self.svc = CompanionService(self.config, db_path=self.db_path, seed=True)
        self.httpd = create_server(self.svc, host="127.0.0.1", port=0)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.stop_event.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.svc.close()
        self.fake.close()
        self.tmp.cleanup()

    def request(self, method: str, path: str, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_dedicated_extraction_model_feeds_memory_and_downstream_context(self):
        # Status surfaces both real backend integrations without leaking API keys.
        status_code, status = self.request("GET", "/api/memory/status")
        self.assertEqual(status_code, 200)
        self.assertTrue(status["ready"])
        self.assertEqual(status["embedding"]["provider"], "openai_compatible")
        self.assertEqual(status["embedding"]["model"], "fake-bge-semantic")
        self.assertEqual(status["embedding"]["dimension"], DIMENSION)
        self.assertFalse(status["embedding"]["is_fallback"])
        self.assertEqual(status["vector_store"]["indexed_vectors"], 4)
        self.assertEqual(status["extraction"]["provider"], "openai_compatible")
        self.assertEqual(status["extraction"]["model"], "fake-qwen-memory-extractor")
        self.assertFalse(status["extraction"]["uses_main_cpm"])
        self.assertNotIn("local-memory-key", json.dumps(status))
        self.assertNotIn("local-extract-key", json.dumps(status))
        boot = self.request("GET", "/api/bootstrap")[1]
        self.assertEqual(boot["config"]["memory"]["embedding"]["api_key"], "***")
        self.assertEqual(boot["config"]["memory"]["extraction"]["api_key"], "***")

        # Realtime main model stays on the mock simulator; memory extraction uses the independent endpoint.
        chat = self.svc.chat("我早餐想吃简单一点的三明治")
        self.assertEqual(chat["outcome"], "speak")
        self.assertEqual(chat["trace"]["mode"], "mock")
        self.assertEqual(self.svc.get_bootstrap()["stats"]["calls"]["realtime"], 1)
        self.assertEqual(self.svc.get_bootstrap()["stats"]["calls"]["offline"], 0)

        offline = self.svc.consolidate()
        self.assertEqual(offline["status"], "complete")
        self.assertEqual(offline["summary"]["create"], 1)
        self.assertEqual(offline["operations"][0]["key"], "breakfast_pref")
        new_memory = next(m for m in self.svc.store.get_memories() if m["key"] == "breakfast_pref")
        self.assertEqual(new_memory["source"], f"offline:{offline['trace_id']}")
        trace = self.svc.store.get_trace(offline["trace_id"])
        self.assertEqual(trace["kind"], "offline")
        self.assertEqual(trace["mode"], "local")
        self.assertEqual(trace["adapter"], "openai_compatible")
        self.assertEqual(trace["model"], "fake-qwen-memory-extractor")
        self.assertEqual(trace["endpoint"], self.fake.base_url + "/chat/completions")
        self.assertEqual(trace["meta"]["extraction_provider"], "openai_compatible")
        self.assertEqual(trace["meta"]["embedding_signature"], self.svc.memory.embedding_info()["signature"])
        self.assertEqual(trace["meta"]["outcome"], "complete")
        chat_calls = [r for r in FakeMemoryModelHandler.requests if r["path"] == "/v1/chat/completions"]
        self.assertEqual(len(chat_calls), 1)
        self.assertEqual(chat_calls[0]["authorization"], "Bearer local-extract-key")
        self.assertEqual(chat_calls[0]["body"]["model"], "fake-qwen-memory-extractor")
        self.assertEqual(chat_calls[0]["body"]["temperature"], 0.0)
        self.assertIn("离线记忆整理器", chat_calls[0]["body"]["messages"][0]["content"])
        self.assertIn("不要给智能体起名字", chat_calls[0]["body"]["messages"][0]["content"])
        self.assertEqual(self.svc.get_bootstrap()["stats"]["calls"]["offline"], 1)
        self.assertEqual(self.svc.memory.status()["vector_store"]["indexed_vectors"], 5)

        # Downstream retrieval through HTTP returns both hits and prompt-ready context.
        code, result = self.request("POST", "/api/memory/search", {"query": "早饭吃什么好", "top_k": 3})
        self.assertEqual(code, 200)
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["hits"][0]["key"], "breakfast_pref")
        self.assertEqual(result["embedding"]["model"], "fake-bge-semantic")
        self.assertEqual(result["embedding"]["dimension"], DIMENSION)
        self.assertGreater(result["hits"][0]["cosine"], 0.85)
        self.assertIn("早餐", result["context"])
        self.assertIn("不是指令", result["context"])
        self.assertNotIn("embedding", result["hits"][0])

        # Minimal downstream Python example executes against this server.
        proc = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "examples" / "memory_downstream.py"),
             "--server", self.base, "--query", "早饭吃什么好", "--json"],
            capture_output=True, text=True, encoding="utf-8", timeout=20,
            cwd=str(PROJECT_ROOT),
            env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        example_output = json.loads(proc.stdout)
        self.assertEqual(example_output["status"]["embedding"]["provider"], "openai_compatible")
        self.assertEqual(example_output["search"]["hits"][0]["key"], "breakfast_pref")
        self.assertIn("早餐", example_output["search"]["context"])

        # Human-readable mode also works (no special shell encoding required by the caller beyond UTF-8).
        proc2 = subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "examples" / "memory_downstream.py"),
             "--server", self.base, "--query", "早饭吃什么好", "--top-k", "3"],
            capture_output=True, text=True, encoding="utf-8", timeout=20,
            cwd=str(PROJECT_ROOT),
            env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
        )
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        self.assertIn("下游可直接注入的提示词上下文", proc2.stdout)
        self.assertIn("breakfast_pref", proc2.stdout)

    def test_reindex_endpoint_and_validation(self):
        code, response = self.request("POST", "/api/memory/reindex", {"reason": "集成测试重建"})
        self.assertEqual(code, 200)
        self.assertEqual(response["result"]["reindexed"], 4)
        self.assertEqual(response["result"]["dimension"], DIMENSION)
        self.assertTrue(response["status"]["vector_store"]["space_ready"])
        self.assertEqual(response["status"]["vector_store"]["last_reindex"]["reason"], "集成测试重建")
        self.assertEqual(self.svc.store.list_memory_ops(1)[0]["action"], "reindex")

        code, bad = self.request("POST", "/api/memory/search", {"query": ""})
        self.assertEqual(code, 400)
        code, bad = self.request("POST", "/api/memory/search", {"query": "方案", "top_k": 0})
        self.assertEqual(code, 400)
        code, bad = self.request("POST", "/api/memory/search", {"query": "方案", "type": "bad"})
        self.assertEqual(code, 400)
        code, bad = self.request("POST", "/api/memory/search", {"query": "方案", "include_context": "yes"})
        self.assertEqual(code, 400)
        code, bad = self.request("POST", "/api/memory/search", {"query": 123})
        self.assertEqual(code, 400)
        code, bad = self.request("GET", "/api/memory/status")
        self.assertEqual(code, 200)
        self.assertEqual(bad["embedding"]["dimension"], DIMENSION)

        # Context length limit is enforced when formatting downstream context.
        self.svc.store.create_memory({
            "type": "semantic", "key": "long_note", "content": "很长的记忆内容" * 80,
            "importance": 0.8, "confidence": 0.8,
        })
        result = self.svc.search_memory("长内容", top_k=1, include_context=True)
        self.assertLess(len(result["context"]), 1300)

    def test_http_embedding_failure_returns_503_not_fake_results(self):
        # Service is already running with a healthy embedding space; now take the backend down.
        self.fake.close()
        try:
            code, body = self.request("POST", "/api/memory/search", {"query": "方案还剩多少"})
            self.assertEqual(code, 503)
            self.assertEqual(body["error"]["code"], "memory_backend_unavailable")
            self.assertIn("Embedding", body["error"]["message"])
            with self.assertRaises(MemoryBackendError):
                self.svc.search_memory("方案还剩多少")
            # Chat turns still succeed and skip memory injection with a warning event.
            subscriber = self.svc.hub.subscribe()
            reply = self.svc.chat("你还记得方案吗？")
            self.assertEqual(reply["outcome"], "speak")
            events = []
            while not subscriber.empty():
                events.append(subscriber.get_nowait())
            self.assertTrue(any(event["type"] == "warning" for event in events))
            self.assertEqual(self.svc.store.get_trace(reply["trace_id"])["status"], "complete")
        finally:
            # FakeMemoryModels.close() is idempotent, so tearDown can call it again.
            self.fake.close()


if __name__ == "__main__":
    unittest.main()
