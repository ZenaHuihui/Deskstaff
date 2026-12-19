"""HTTP API, SSE, memory CRUD, and session/reset tests for the local server."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from companion.agent import CompanionService
from companion.server import create_server

from tests.helpers import make_config


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "server.db"
        self.config = make_config(self.db_path)
        self.svc = CompanionService(self.config, db_path=self.db_path, seed=True)
        self.httpd = create_server(self.svc, host="127.0.0.1", port=0, verbose=False)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.stop_event.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        self.svc.close()
        self.tmp.cleanup()

    def request(self, method: str, path: str, body=None, raw_bytes: bytes | None = None):
        headers = {}
        data = None
        if raw_bytes is not None:
            data = raw_bytes
            headers["Content-Type"] = "application/json"
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                payload = response.read()
                content_type = response.headers.get("Content-Type", "")
                if "application/json" in content_type:
                    return response.status, json.loads(payload.decode("utf-8"))
                return response.status, payload.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            payload = exc.read().decode("utf-8", errors="replace")
            try:
                return exc.code, json.loads(payload)
            except json.JSONDecodeError:
                return exc.code, payload

    # -------------------------------------------------------------- static
    def test_static_dashboard_health_and_bootstrap(self):
        status, html = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("智能体开发控制台", html)
        self.assertIn("当前为开发者级调试室", html)
        self.assertIn("面向用户的客户端是另一套独立界面", html)
        self.assertNotIn("小\u6816", html)
        self.assertNotIn("petMirror", html)
        self.assertNotIn("桌宠", html)
        self.assertNotIn("宠物", html)
        self.assertIn("/assets/app.js", html)
        status, css = self.request("GET", "/assets/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("--accent", css)
        status, js = self.request("GET", "/assets/app.js")
        self.assertEqual(status, 200)
        self.assertIn("function handleEvent", js)
        self.assertIn("function runStory", js)
        status, favicon = self.request("GET", "/favicon.ico")
        self.assertEqual(status, 204)

        status, health = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["provider"], "mock")
        self.assertTrue(health["is_mock"])
        self.assertFalse(health["generating"])

        status, boot = self.request("GET", "/api/bootstrap")
        self.assertEqual(status, 200)
        self.assertEqual(boot["app"]["name"], "智能体开发控制台")
        self.assertEqual(boot["app"]["ui_tier"], "developer")
        self.assertEqual(boot["app"]["agent_name"], "")
        self.assertIn("memory_status", boot)
        self.assertEqual(boot["memory_status"]["embedding"]["provider"], "hash")
        self.assertEqual(boot["memory_status"]["vector_store"]["indexed_vectors"], 4)
        self.assertEqual(len(boot["memories"]), 4)
        self.assertEqual(boot["config"]["model"]["provider"], "mock")
        self.assertEqual(boot["config"]["model"]["realtime"]["api_key"], "***")
        self.assertEqual(boot["stats"]["calls"]["total"], 0)
        self.assertEqual(boot["working_memory"]["presence"], "unknown")
        self.assertIn("feed_seq", boot)
        self.assertIsInstance(boot["feed_seq"], int)
        self.assertGreaterEqual(boot["feed_seq"], 0)

        status, err = self.request("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertEqual(err["error"]["code"], "not_found")
        status, err = self.request("GET", "/assets/..%2Fcompanion%2Fconfig.py")
        self.assertEqual(status, 404)

    # ------------------------------------------------------ realtime + trace
    def test_perception_chat_feed_and_trace_detail(self):
        status, arrival = self.request("POST", "/api/perception", {
            "source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前，准备开始工作",
        })
        self.assertEqual(status, 200)
        self.assertEqual(arrival["outcome"], "speak")
        self.assertIn("还剩最后两页", arrival["speech"])

        status, reply = self.request("POST", "/api/chat", {"message": "对，感觉有点乱"})
        self.assertEqual(status, 200)
        self.assertEqual(reply["outcome"], "speak")
        self.assertIn("先说现状", reply["speech"])

        status, boot = self.request("GET", "/api/bootstrap")
        self.assertEqual(boot["stats"]["calls"]["realtime"], 2)
        self.assertEqual(boot["stats"]["turns"]["fired"], 2)
        self.assertEqual(len(boot["turns"]), 3)  # assistant greeting + user + assistant reply
        self.assertEqual(boot["turns"][1]["role"], "user")
        self.assertEqual(boot["turns"][2]["kind"], "reply")
        self.assertEqual(len(boot["events"]), 2)

        status, traces = self.request("GET", "/api/traces")
        self.assertEqual(status, 200)
        self.assertEqual(len(traces["traces"]), 2)
        newest = traces["traces"][0]
        self.assertEqual(newest["id"], reply["trace_id"])
        self.assertEqual(newest["status"], "complete")
        self.assertNotIn("request", newest)  # list response is summary only

        status, detail = self.request("GET", f"/api/traces/{reply['trace_id']}")
        self.assertEqual(status, 200)
        trace = detail["trace"]
        self.assertEqual(trace["mode"], "mock")
        self.assertEqual(trace["adapter"], "mock_local")
        self.assertEqual(trace["meta"]["outcome"], "speak")
        self.assertIn("先说现状", trace["meta"]["speech"])
        self.assertGreater(trace["meta"]["chunk_count"], 5)
        self.assertGreaterEqual(trace["latency_ms"], 0)
        self.assertEqual(trace["request"]["messages"][0]["role"], "system")
        self.assertIn("桌面数字伙伴", trace["request"]["messages"][0]["content"])
        self.assertIn("不要给自己起名字", trace["request"]["messages"][0]["content"])
        self.assertEqual(trace["request"]["memory_backend"]["signature"], "hash:hash-ngram-256")
        self.assertTrue(trace["request"]["retrieved_memories"])
        retrieved = trace["request"]["retrieved_memories"][0]
        self.assertTrue({"id", "type", "key", "content", "score", "cosine"} <= set(retrieved))
        self.assertIn("用户", retrieved["content"] + retrieved["key"])
        self.assertIn("对，感觉有点乱", trace["response"]["raw"] + trace["request"]["messages"][1]["content"])
        self.assertTrue(trace["request"]["retrieved_memories"])
        self.assertGreater(trace["request"]["retrieved_memories"][0]["score"], 0)

        status, feed = self.request("GET", "/api/feed?after=0&limit=500")
        self.assertEqual(status, 200)
        types = [event["type"] for event in feed["events"]]
        self.assertIn("perception.received", types)
        self.assertIn("trigger.fired", types)
        self.assertIn("speech.delta", types)
        self.assertIn("speech.done", types)
        self.assertIn("turn.done", types)
        self.assertNotIn("pet.state", types)
        self.assertGreater(feed["latest_seq"], 0)

        status, missing = self.request("GET", "/api/traces/tr_missing")
        self.assertEqual(status, 404)

    # --------------------------------------------------------------- memory
    def test_memory_crud_search_validation_and_consolidation(self):
        status, created = self.request("POST", "/api/memories", {
            "type": "semantic", "key": "warm_water_habit", "content": "用户习惯早上喝一杯温水。",
            "tags": "习惯, 健康", "importance": 0.77, "confidence": 0.83,
        })
        self.assertEqual(status, 201)
        memory = created["memory"]
        self.assertEqual(memory["tags"], ["习惯", "健康"])
        self.assertEqual(memory["source"], "manual")
        self.assertEqual(self.svc.store.stats(self.svc.session_id)["memories"]["total"], 5)
        mem_id = memory["id"]

        status, duplicate = self.request("POST", "/api/memories", {
            "type": "semantic", "key": "warm_water_habit", "content": "重复 key",
        })
        self.assertEqual(status, 400)
        self.assertIn("已存在", duplicate["error"]["message"])

        status, invalid = self.request("POST", "/api/memories", {"type": "bad", "content": "x"})
        self.assertEqual(status, 400)

        status, found = self.request("GET", "/api/memories?q=" + urllib.request.quote("早上喝温水"))
        self.assertEqual(status, 200)
        self.assertTrue(found["memories"])
        self.assertEqual(found["memories"][0]["key"], "warm_water_habit")
        self.assertIn("search_score", found["memories"][0])

        status, updated = self.request("PUT", f"/api/memories/{mem_id}", {
            "content": "用户习惯每天早上喝一杯温水。", "importance": 0.8, "key": "warm_water_habit",
            "type": "semantic", "tags": ["习惯", "健康", "早晨"],
        })
        self.assertEqual(status, 200)
        self.assertEqual(updated["memory"]["content"], "用户习惯每天早上喝一杯温水。")
        self.assertEqual(updated["memory"]["importance"], 0.8)

        status, removed = self.request("DELETE", f"/api/memories/{mem_id}")
        self.assertEqual(status, 200)
        self.assertEqual(removed["removed"]["key"], "warm_water_habit")
        self.assertEqual(self.svc.store.stats(self.svc.session_id)["memories"]["total"], 4)
        status, missing = self.request("DELETE", f"/api/memories/{mem_id}")
        self.assertEqual(status, 404)

        # Offline consolidation API: chat then trigger the offline model call.
        status, chat = self.request("POST", "/api/chat", {"message": "我习惯每天晚上十一点睡觉，别忘了。"})
        self.assertEqual(status, 200)
        self.assertEqual(chat["outcome"], "speak")
        status, offline = self.request("POST", "/api/memory/consolidate", {})
        self.assertEqual(status, 200)
        self.assertEqual(offline["status"], "complete")
        self.assertGreaterEqual(offline["summary"]["create"], 1)
        status, keys = self.request("GET", "/api/memories?q=" + urllib.request.quote("晚上十一点睡觉"))
        self.assertEqual(status, 200)
        self.assertTrue(any("晚上十一点睡觉" in m["content"] for m in keys["memories"]))
        status, ops = self.request("GET", "/api/memory/ops?limit=50")
        self.assertEqual(status, 200)
        self.assertTrue(any(op["action"] == "create" and op["trace_id"] == offline["trace_id"] for op in ops["operations"]))

    # --------------------------------------------- settings / protocol / reset
    def test_settings_protocol_parser_and_validation(self):
        status, updated = self.request("PATCH", "/api/settings", {"quiet_mode": True, "cooldown_seconds": 12.5, "min_confidence": 0.7})
        self.assertEqual(status, 200)
        self.assertTrue(updated["settings"]["quiet_mode"])
        self.assertEqual(updated["settings"]["cooldown_seconds"], 12.5)
        self.assertEqual(updated["settings"]["min_confidence"], 0.7)

        status, suppressed = self.request("POST", "/api/perception", {
            "source": "camera", "kind": "presence_enter", "label": "用户坐到电脑前",
        })
        self.assertEqual(status, 200)
        self.assertEqual(suppressed["outcome"], "suppressed")

        status, direct = self.request("POST", "/api/chat", {"message": "你好"})
        self.assertEqual(direct["outcome"], "speak")

        raw = (
            '<trigger type="proactive" intent="focus_support" confidence="0.86" urgency="0.42" reason="切页"/>'
            '<speak tone="warm">这一页要不要一起理一理？</speak>'
        )
        status, parsed = self.request("POST", "/api/protocol/parse", {"raw": raw})
        self.assertEqual(status, 200)
        self.assertEqual(parsed["summary"]["speech"], "这一页要不要一起理一理？")
        self.assertEqual(parsed["summary"]["triggers"][0]["trigger"]["intent"], "focus_support")
        self.assertEqual("".join(c["text"] for c in parsed["chunks"] if c["text"]), raw)
        self.assertGreater(len(parsed["chunks"]), 5)

        status, bad_chunks = self.request("POST", "/api/protocol/parse", {"raw": raw, "chunks": ["abc"]})
        self.assertEqual(status, 400)
        self.assertIn("拼接后", bad_chunks["error"]["message"])
        status, bad = self.request("POST", "/api/protocol/parse", {"raw": 123})
        self.assertEqual(status, 400)

        status, malformed = self.request("POST", "/api/chat", raw_bytes=b"{not json")
        self.assertEqual(status, 400)
        status, empty = self.request("POST", "/api/chat", {"message": "   "})
        self.assertEqual(status, 400)
        status, not_object = self.request("POST", "/api/chat", raw_bytes=b"[]")
        self.assertEqual(status, 400)

        status, cleared = self.request("POST", "/api/working/clear", {})
        self.assertEqual(status, 200)
        self.assertEqual(cleared["working_memory"]["presence"], "unknown")

    def test_new_session_keeps_memories_and_reset_restores_defaults(self):
        self.request("POST", "/api/chat", {"message": "我习惯每天早上七点喝温水。"})
        offline = self.request("POST", "/api/memory/consolidate", {})[1]
        self.assertGreaterEqual(offline["summary"]["create"], 1)
        count_before = self.svc.store.stats(self.svc.session_id)["memories"]["total"]
        self.assertGreater(count_before, 4)
        old_session = self.svc.session_id

        status, new = self.request("POST", "/api/session/new", {"title": "第二天"})
        self.assertEqual(status, 200)
        self.assertNotEqual(new["session"]["id"], old_session)
        status, boot = self.request("GET", "/api/bootstrap")
        self.assertEqual(boot["session"]["id"], new["session"]["id"])
        self.assertEqual(len(boot["memories"]), count_before)
        self.assertEqual(boot["working_memory"]["presence"], "unknown")
        self.assertEqual(boot["turns"], [])
        self.assertEqual(boot["stats"]["turns"]["total"], 0)
        # Calls/memory counts are global across sessions; session turn stats reset.
        self.assertGreaterEqual(boot["stats"]["calls"]["realtime"], 1)
        self.assertGreaterEqual(boot["stats"]["calls"]["offline"], 1)

        status, chat = self.request("POST", "/api/chat", {"message": "还记得我早上喝温水吗？"})
        self.assertEqual(chat["outcome"], "speak")
        detail = self.request("GET", f"/api/traces/{chat['trace_id']}")[1]["trace"]
        self.assertTrue(any("温水" in m["content"] for m in detail["request"]["retrieved_memories"]))

        self.request("PATCH", "/api/settings", {"quiet_mode": True, "cooldown_seconds": 5})
        status, reset = self.request("POST", "/api/reset", {})
        self.assertEqual(status, 200)
        self.assertEqual(reset["session"]["id"], self.svc.session_id)
        status, boot = self.request("GET", "/api/bootstrap")
        self.assertEqual(len(boot["memories"]), 4)
        self.assertEqual(boot["stats"]["calls"]["total"], 0)
        self.assertFalse(boot["settings"]["quiet_mode"])
        self.assertEqual(boot["settings"]["cooldown_seconds"], 35)
        self.assertEqual(boot["working_memory"]["presence"], "unknown")
        self.assertEqual(boot["turns"], [])
        self.assertEqual(boot["events"], [])

    # -------------------------------------------------------------------- SSE
    def test_sse_stream_delivers_events_until_turn_done(self):
        stream = urllib.request.urlopen(self.base + "/api/stream", timeout=6)
        try:
            first = stream.readline().decode("utf-8")
            self.assertTrue(first.startswith(": connected"))
            box = {}

            def trigger():
                try:
                    box["response"] = self.request("POST", "/api/chat", {"message": "讲个简短的回应"})
                except Exception as exc:  # noqa: BLE001
                    box["error"] = exc

            worker = threading.Thread(target=trigger, daemon=True)
            worker.start()
            events = []
            deadline = time.time() + 6
            saw_done = False
            saw_stats_after_done = False
            while time.time() < deadline and not saw_stats_after_done:
                raw = stream.readline()
                if not raw:
                    break
                line = raw.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = json.loads(line[5:].strip())
                events.append(payload)
                if payload["type"] == "turn.done" and payload["data"].get("outcome") == "speak":
                    saw_done = True
                if saw_done and payload["type"] == "stats.updated":
                    saw_stats_after_done = True
            worker.join(timeout=3)
            self.assertIn("response", box)
            self.assertEqual(box["response"][0], 200)
            self.assertTrue(saw_done, f"did not receive turn.done; got {[e['type'] for e in events]}")
            types = [event["type"] for event in events]
            self.assertIn("perception.received", types)
            self.assertIn("trigger.fired", types)
            self.assertIn("speech.delta", types)
            self.assertIn("speech.done", types)
            self.assertIn("wm.updated", types)
            self.assertIn("stats.updated", types)
            for event in events:
                self.assertIn("session_id", event)
                self.assertIn("ts", event)
        finally:
            stream.close()


if __name__ == "__main__":
    unittest.main()
