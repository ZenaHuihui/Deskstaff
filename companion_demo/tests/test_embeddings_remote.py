"""Tests for remote/local OpenAI-compatible embedding providers and API-key handling."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from companion.embeddings import EmbeddingBackendError, build_embedding, embedding_provider_catalog
from companion.memory import MemoryStore


class _EmbedHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.requests.append({
            "path": self.path,
            "auth": self.headers.get("Authorization", ""),
            "body": body,
        })
        if self.server.fail_once:
            self.server.fail_once = False
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b'{"error":"busy"}')
            return
        inputs = body.get("input") or []
        data = []
        for index, text in enumerate(inputs):
            vector = [0.0] * 32
            for pos, ch in enumerate(str(text)[:32]):
                vector[(ord(ch) + pos) % 32] += 1.0
            norm = sum(v * v for v in vector) ** 0.5 or 1.0
            data.append({"object": "embedding", "index": index, "embedding": [v / norm for v in vector]})
        payload = json.dumps({"object": "list", "model": body.get("model"), "data": data}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class RemoteEmbeddingTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _EmbedHandler)
        self.server.requests = []
        self.server.fail_once = False
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        self._old = {k: os.environ.get(k) for k in ("EMBEDDING_API_KEY", "SILICONFLOW_API_KEY", "TEST_EMBED_KEY")}
        for k in self._old:
            os.environ.pop(k, None)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _remote_cfg(self, **extra):
        cfg = {
            "provider": "remote_openai",
            "base_url": self.base_url,
            "embed_path": "/embeddings",
            "model": "Qwen/Qwen3-Embedding-0.6B",
            "api_key_env": "TEST_EMBED_KEY",
            "dimension": 0,
            "timeout_seconds": 5,
            "batch_size": 8,
        }
        cfg.update(extra)
        return cfg

    def test_remote_provider_uses_env_key_and_never_leaks_it(self):
        os.environ["TEST_EMBED_KEY"] = "embed-secret-123"
        embedder = build_embedding(self._remote_cfg())
        self.assertEqual(embedder.mode, "remote_openai_compatible")
        self.assertTrue(embedder.is_remote)
        vectors = embedder.embed_batch(["第一段文字", "second text"])
        self.assertEqual(len(vectors), 2)
        self.assertEqual(len(vectors[0]), 32)
        self.assertEqual(embedder.dimension, 32)
        req = self.server.requests[0]
        self.assertEqual(req["path"], "/v1/embeddings")
        self.assertEqual(req["auth"], "Bearer embed-secret-123")
        self.assertEqual(req["body"]["model"], "Qwen/Qwen3-Embedding-0.6B")
        self.assertEqual(req["body"]["encoding_format"], "float")
        meta_text = json.dumps(embedder.meta(), ensure_ascii=False)
        self.assertNotIn("embed-secret-123", meta_text)
        self.assertTrue(embedder.meta()["api_key_configured"])
        self.assertEqual(embedder.meta()["api_key_source"], "TEST_EMBED_KEY")
        self.assertTrue(embedder.signature.startswith("remote_openai_compatible:Qwen/Qwen3-Embedding-0.6B@"))

    def test_missing_remote_key_raises_clear_error_without_request(self):
        embedder = build_embedding(self._remote_cfg())
        with self.assertRaises(EmbeddingBackendError) as ctx:
            embedder.embed_batch(["hi"])
        self.assertIn("EMBEDDING_API_KEY", str(ctx.exception))
        self.assertEqual(len(self.server.requests), 0)
        self.assertFalse(embedder.meta()["api_key_configured"])

    def test_retry_on_transient_503(self):
        os.environ["TEST_EMBED_KEY"] = "k"
        self.server.fail_once = True
        embedder = build_embedding(self._remote_cfg(max_retries=1))
        vectors = embedder.embed_batch(["retry me"])
        self.assertEqual(len(vectors[0]), 32)
        self.assertEqual(len(self.server.requests), 2)

    def test_local_provider_shares_the_same_contract_and_signature_differs(self):
        local = build_embedding(self._remote_cfg(provider="local_openai", api_key_env=""))
        self.assertEqual(local.mode, "local_openai_compatible")
        self.assertFalse(local.is_remote)
        vectors = local.embed_batch(["本地部署"])
        self.assertEqual(len(vectors[0]), 32)
        self.assertEqual(self.server.requests[0]["auth"], "Bearer local")
        os.environ["TEST_EMBED_KEY"] = "k"
        remote = build_embedding(self._remote_cfg())
        self.assertNotEqual(local.signature, remote.signature)

    def test_switching_provider_reindexes_memory_store(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        db = Path(tmp.name) / "embed.db"
        try:
            from companion.embeddings import HashEmbedding
            legacy = MemoryStore(db, HashEmbedding(64), seed=True)
            legacy.create_memory({"type": "semantic", "key": "pref", "content": "用户喜欢先听结论。"}, source="test")
            legacy.close()
            os.environ["TEST_EMBED_KEY"] = "k"
            embedder = build_embedding(self._remote_cfg())
            reopened = MemoryStore(db, embedder, seed=True)
            status = reopened.index_status()
            self.assertTrue(status["space_ready"])
            self.assertEqual(status["signature"], embedder.signature)
            self.assertGreaterEqual(len(self.server.requests), 1)
            self.assertIn("remote_openai_compatible", reopened.get_meta("embedding_signature"))
            reopened.close()
        finally:
            tmp.cleanup()

    def test_catalog_mentions_recommended_model_and_local_path(self):
        catalog = embedding_provider_catalog()
        self.assertEqual(len(catalog), 2)
        self.assertEqual(catalog[0]["recommended_model"], "Qwen/Qwen3-Embedding-0.6B")
        self.assertIn("BAAI/bge-m3", catalog[0]["alternatives"])
        self.assertEqual(catalog[1]["provider"], "local_openai")


if __name__ == "__main__":
    unittest.main()
