"""Verify the real OpenAI-compatible streaming adapter against a local stub server."""
from __future__ import annotations

import json
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from companion.agent import CompanionService

from tests.helpers import make_config


class FakeLocalModelHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    requests: list[dict] = []

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        type(self).requests.append({
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "body": body,
        })
        system = str(body["messages"][0]["content"])
        user_content = body["messages"][-1]["content"]
        user_text = user_content if isinstance(user_content, str) else json.dumps(user_content, ensure_ascii=False)
        if "离线记忆整理器" in system:
            raw = (
                '```json\n{"operations":[{"action":"upsert","type":"semantic","key":"local_pref",'
                '"content":"用户喜欢在本地完成全部推理。","tags":["本地模型"],"importance":0.72,'
                '"confidence":0.81,"reason":"用户明确表达"}]}\n```'
            )
        elif "用户直接发言" in user_text and "先用 type=" in user_text:
            raw = (
                '<trigger type="reply" intent="chat_reply" confidence="1.00" urgency="0.60" reason="回应用户"/>'
                '<speak tone="warm">本地模型已经接上了，我会记得你刚才说的话。</speak>'
            )
        else:
            raw = (
                '<trigger type="proactive" intent="local_probe" confidence="0.88" urgency="0.40" reason="本地流式测试"/>'
                '<speak tone="warm">本地模型的流式输出已经到啦。</speak>'
            )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        sizes = [3, 1, 5, 2, 9, 4, 7]
        index = 0
        step = 0
        while index < len(raw):
            size = sizes[step % len(sizes)]
            piece = raw[index:index + size]
            index += size
            step += 1
            chunk = {
                "id": "chatcmpl-local-test",
                "object": "chat.completion.chunk",
                "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}],
            }
            line = "data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n"
            self.wfile.write(line.encode("utf-8"))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


class LocalAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeLocalModelHandler)
        cls.port = cls.httpd.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def setUp(self):
        FakeLocalModelHandler.requests = []
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "local.db"
        overrides = {
            "model": {
                "provider": "openai_compatible",
                "display_name": "CPM-o 4.5 · 本地假端点",
                "realtime": {
                    "base_url": self.base + "/v1",
                    "model": "MiniCPM-o-4_5-test",
                    "api_key": "local-test-key",
                    "timeout_seconds": 5,
                    "max_tokens": 128,
                },
                "offline": {
                    "base_url": self.base + "/v1",
                    "model": "MiniCPM-o-4_5-test",
                    "api_key": "local-test-key",
                    "timeout_seconds": 5,
                    "max_tokens": 400,
                },
            },
        }
        self.config = make_config(self.db_path, overrides=overrides)
        self.svc = CompanionService(self.config, db_path=self.db_path, seed=True)

    def tearDown(self):
        self.svc.close()
        self.tmp.cleanup()

    def test_realtime_chat_uses_openai_compatible_sse_adapter(self):
        result = self.svc.chat("测试一下本地模型")
        self.assertEqual(result["outcome"], "speak")
        self.assertEqual(result["trigger"]["type"], "reply")
        self.assertEqual(result["speech"], "本地模型已经接上了，我会记得你刚才说的话。")
        trace = self.svc.store.get_trace(result["trace_id"])
        self.assertEqual(trace["status"], "complete")
        self.assertEqual(trace["mode"], "local")
        self.assertEqual(trace["adapter"], "openai_compatible")
        self.assertEqual(trace["model"], "MiniCPM-o-4_5-test")
        self.assertEqual(trace["endpoint"], self.base + "/v1/chat/completions")
        self.assertIsNone(trace["error"])
        self.assertIsNotNone(trace["ttft_ms"])
        self.assertGreaterEqual(trace["latency_ms"], 0)
        self.assertGreater(trace["meta"]["chunk_count"], 3)
        self.assertEqual({event["kind"] for event in trace["response"]["events"]} >= {"trigger", "speak_start", "speech_delta", "speak_end"}, True)
        self.assertEqual(len(FakeLocalModelHandler.requests), 1)
        sent = FakeLocalModelHandler.requests[0]
        self.assertEqual(sent["path"], "/v1/chat/completions")
        self.assertEqual(sent["authorization"], "Bearer local-test-key")
        self.assertEqual(sent["body"]["model"], "MiniCPM-o-4_5-test")
        self.assertTrue(sent["body"]["stream"])
        self.assertEqual(sent["body"]["temperature"], 0.4)
        self.assertEqual(sent["body"]["max_tokens"], 128)
        system_prompt = sent["body"]["messages"][0]["content"]
        self.assertIn("尚未设定固定名称的桌面数字伙伴", system_prompt)
        self.assertIn("不要给自己起名字", system_prompt)
        self.assertIn("<trigger", system_prompt)
        self.assertIn("<listen", system_prompt)

    def test_realtime_perception_stream_and_offline_consolidation_through_adapter(self):
        observed = self.svc.observe_event({"source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前"})
        self.assertEqual(observed["outcome"], "speak")
        self.assertEqual(observed["speech"], "本地模型的流式输出已经到啦。")
        self.assertEqual(observed["trigger"]["intent"], "local_probe")
        self.assertEqual(observed["trace"]["mode"], "local")
        self.assertEqual(self.svc.get_bootstrap()["stats"]["calls"]["realtime"], 1)

        offline = self.svc.consolidate()
        self.assertEqual(offline["status"], "complete")
        self.assertEqual(offline["summary"]["create"], 1)
        self.assertEqual(offline["operations"][0]["key"], "local_pref")
        mem = next(m for m in self.svc.store.get_memories() if m["key"] == "local_pref")
        self.assertEqual(mem["source"], f"offline:{offline['trace_id']}")
        offline_trace = self.svc.store.get_trace(offline["trace_id"])
        self.assertEqual(offline_trace["kind"], "offline")
        self.assertEqual(offline_trace["mode"], "local")
        self.assertEqual(offline_trace["status"], "complete")
        self.assertEqual(offline_trace["meta"]["outcome"], "complete")
        self.assertEqual(offline_trace["meta"]["operation_count"], 1)
        # Offline adapter uses its own config (temperature 0.1, max_tokens 400) and same model.
        offline_req = FakeLocalModelHandler.requests[-1]["body"]
        self.assertEqual(offline_req["temperature"], 0.1)
        self.assertEqual(offline_req["max_tokens"], 400)
        self.assertEqual(len(FakeLocalModelHandler.requests), 2)

        again = self.svc.consolidate()
        self.assertEqual(again["summary"]["reinforce"], 1)
        self.assertEqual(again["summary"]["create"], 0)
        self.assertEqual(len([m for m in self.svc.store.get_memories() if m["key"] == "local_pref"]), 1)

    def test_connection_failure_is_traceable_and_does_not_crash_agent(self):
        # Grab a free port, then close it so nothing is listening.
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        dead_port = probe.getsockname()[1]
        probe.close()
        self.svc.config["model"]["realtime"]["base_url"] = f"http://127.0.0.1:{dead_port}/v1"
        from companion.model_adapters import build_adapters
        self.svc.realtime_adapter, _ = build_adapters(self.svc.config)
        self.svc.realtime_adapter.timeout = 1.0
        result = self.svc.chat("这条消息会失败")
        self.assertEqual(result["outcome"], "error")
        self.assertEqual(result["speech"], "")
        trace = self.svc.store.get_trace(result["trace_id"])
        self.assertEqual(trace["status"], "error")
        self.assertIn("无法连接本地模型服务", trace["error"])
        turns = self.svc.store.get_turns(self.svc.session_id)
        self.assertEqual([t["role"] for t in turns], ["user"])
        self.assertEqual(self.svc.get_bootstrap()["stats"]["calls"]["errors"], 1)
        self.assertFalse(self.svc.is_generating())
        self.assertNotIn("pet_state", self.svc.get_bootstrap())


if __name__ == "__main__":
    unittest.main()
