"""Contract tests for the FastAPI access layer (skipped when deps are absent)."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from companion.agent import CompanionService
from companion.chief import ChiefService
from companion.config import PROJECT_ROOT, deep_merge, load_config

try:
    from fastapi.testclient import TestClient

    HAS_FASTAPI = True
except Exception:  # noqa: BLE001 - optional dependencies
    TestClient = None
    HAS_FASTAPI = False


@unittest.skipUnless(HAS_FASTAPI, "FastAPI dependencies are not installed")
class FastApiAccessLayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        config = load_config(PROJECT_ROOT / "config" / "chief.mock.json")
        config = deep_merge(config, {
            "agent": {"mock_initial_delay_ms": 0, "mock_chunk_delay_ms": 0},
            "chief": {
                "external_poll_interval_ms": 60,
                "external_timeout_seconds": 8,
                "data_dir": str(Path(cls.tmp.name) / "artifacts"),
                "persona_dir": str(Path(cls.tmp.name) / "personas"),
                "approval_ttl_seconds": 3600,
            },
        })
        db_path = Path(cls.tmp.name) / "chief.db"
        config["storage"]["db_path"] = str(db_path)
        from companion.api.app import create_app

        cls.app = create_app(config, db_path=db_path, port=8799)
        cls.client_cm = TestClient(cls.app)
        cls.client = cls.client_cm.__enter__()
        cls.chief = cls.app.state.services.chief

    @classmethod
    def tearDownClass(cls):
        cls.client_cm.__exit__(None, None, None)
        cls.tmp.cleanup()

    def test_health_contract_and_schema(self):
        health = self.client.get("/api/chief/health")
        self.assertEqual(health.status_code, 200)
        body = health.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["model_provider"], "mock")
        self.assertEqual(body["service"], "chief-of-staff-demo")

        contract = self.client.get("/api/chief/client-contract")
        self.assertEqual(contract.status_code, 200)
        self.assertIn("endpoints", contract.json())
        self.assertTrue(contract.json()["base_url"].startswith("http://"))

        schema = self.client.get("/api/chief/personas/schema")
        self.assertEqual(schema.status_code, 200)
        self.assertEqual(schema.json()["protocol"], "chief.persona/v1")

    def test_dashboard_state_hire_and_memory(self):
        state = self.client.get("/api/chief/dashboard/state")
        self.assertEqual(state.status_code, 200)
        self.assertIn("onboarded", state.json())

        hired = self.client.post("/api/chief/dashboard/personas/linyan/hire", json={
            "staff_id": "linyan",
            "name": "林砚",
            "traits_vector": {"openness": 70, "conscientiousness": 90, "extraversion": 35,
                              "agreeableness": 65, "emotionalStability": 90},
            "preferences": {"callName": "你"},
            "hiring_brief": {"title": "测试岗位"},
        })
        self.assertEqual(hired.status_code, 200, hired.text)
        self.assertTrue(hired.json()["ok"])

        created = self.client.post("/api/chief/dashboard/memory", json={
            "layer": "semantic", "content": "用户给窗台上的盆栽取名青柚", "source": "测试",
        })
        self.assertEqual(created.status_code, 200, created.text)
        item = created.json()["item"]
        listing = self.client.get("/api/chief/dashboard/memory?layer=semantic")
        self.assertEqual(listing.status_code, 200)
        self.assertTrue(any(row["id"] == item["id"] for row in listing.json()["items"]))
        self.assertEqual(self.client.delete(f"/api/chief/dashboard/memory/{item['id']}").status_code, 200)

    def test_chat_json_and_sse_sequence(self):
        plain = self.client.post("/api/chief/chat", json={"message": "你好", "force_channel": "chat"})
        self.assertEqual(plain.status_code, 200, plain.text)
        self.assertIn("reply", plain.json())

        with self.client.stream("POST", "/api/chief/chat/stream",
                                json={"message": "你好", "force_channel": "chat"}) as response:
            self.assertEqual(response.status_code, 200)
            events = []
            for line in response.iter_lines():
                if line.startswith("data:"):
                    events.append(json.loads(line[5:]))
        names = [event["event"] for event in events]
        self.assertIn("done", names)
        self.assertTrue(all(name in {"delta", "done", "error"} for name in names))
        done = [event for event in events if event["event"] == "done"][0]
        self.assertIn("reply", done)

    def test_error_envelopes_and_validation_mapping(self):
        missing = self.client.get("/api/chief/tasks/nope")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["error"]["code"], "not_found")

        bad_json = self.client.post("/api/chief/chat", content=b"{not json",
                                    headers={"Content-Type": "application/json"})
        self.assertEqual(bad_json.status_code, 400)
        self.assertEqual(bad_json.json()["error"]["code"], "bad_request")

        bad_message = self.client.post("/api/chief/chat", json={"message": 123})
        self.assertEqual(bad_message.status_code, 400)
        self.assertIn("message", bad_message.json()["error"]["message"])

        self.assertEqual(self.client.get("/api/chief/unknown-route").status_code, 404)
        self.assertEqual(self.client.get("/api/chief/personas/BAD").status_code, 404)
        self.assertEqual(self.client.post("/demo-agent/.well-known/agent-card.json").status_code, 405)

    def test_model_busy_returns_409_before_stream(self):
        from companion.hackson_model import ModelBusy

        original = self.chief.chat

        def busy(**kwargs):
            raise ModelBusy("MiniCPM 正在处理另一会话，请稍后重试")

        self.chief.chat = busy
        try:
            plain = self.client.post("/api/chief/chat", json={"message": "你好"})
            self.assertEqual(plain.status_code, 409)
            self.assertEqual(plain.json()["error"]["code"], "model_busy")
            stream = self.client.post("/api/chief/chat/stream", json={"message": "你好"})
            self.assertEqual(stream.status_code, 409)
            self.assertEqual(stream.json()["error"]["code"], "model_busy")
        finally:
            self.chief.chat = original

    def test_tasks_demo_agent_legacy_static_and_cors(self):
        tasks = self.client.get("/api/chief/tasks")
        self.assertEqual(tasks.status_code, 200)
        self.assertIn("tasks", tasks.json())

        card = self.client.get("/demo-agent/.well-known/agent-card.json")
        self.assertEqual(card.status_code, 200)
        self.assertIn("supportedInterfaces", card.json())

        legacy_health = self.client.get("/api/health")
        self.assertEqual(legacy_health.status_code, 200)
        self.assertEqual(legacy_health.json()["service"], "companion-demo")

        console = self.client.get("/chief")
        self.assertEqual(console.status_code, 200)
        self.assertIn("text/html", console.headers["content-type"])

        preflight = self.client.options(
            "/api/chief/health",
            headers={"Origin": "http://127.0.0.1:5173", "Access-Control-Request-Method": "GET"},
        )
        self.assertEqual(preflight.status_code, 204)
        self.assertEqual(preflight.headers.get("access-control-allow-origin"), "http://127.0.0.1:5173")
        self.assertTrue(preflight.headers.get("x-request-id"))

        spec = self.client.get("/openapi.json")
        self.assertEqual(spec.status_code, 200)
        self.assertIn("/api/chief/health", spec.json()["paths"])
        self.assertIn("/api/chief/chat/stream", spec.json()["paths"])

    def test_task_lifecycle_via_fastapi(self):
        with self.client.stream("POST", "/api/chief/chat/stream", json={
            "message": "帮我整理一下本周的会议要点", "force_channel": "task",
        }) as response:
            self.assertEqual(response.status_code, 200)
            events = [json.loads(line[5:]) for line in response.iter_lines() if line.startswith("data:")]
        done = [event for event in events if event["event"] == "done"][0]
        self.assertEqual(done.get("channel"), "task")
        task_id = done["task"]["id"]
        deadline = time.time() + 8
        task = None
        while time.time() < deadline:
            payload = self.client.get(f"/api/chief/tasks/{task_id}").json()["task"]
            task = payload
            if payload["state"] in {"COMPLETED", "FAILED", "CANCELED", "GATE_DENIED", "EXPIRED"}:
                break
            time.sleep(0.05)
        self.assertIsNotNone(task)
        self.assertEqual(task["state"], "COMPLETED", task.get("error"))

    def test_realtime_capabilities_and_session_lifecycle(self):
        caps = self.client.get("/api/chief/realtime/capabilities")
        self.assertEqual(caps.status_code, 200)
        self.assertIn("audio", caps.json()["modes"])

        created = self.client.post("/api/chief/realtime/sessions", json={"mode": "audio"})
        self.assertEqual(created.status_code, 201, created.text)
        session_id = created.json()["session"]["id"]
        detail = self.client.get(f"/api/chief/realtime/sessions/{session_id}")
        self.assertEqual(detail.status_code, 200)
        closed = self.client.post(f"/api/chief/realtime/sessions/{session_id}/close", json={"reason": "test"})
        self.assertEqual(closed.status_code, 200)
        self.assertEqual(closed.json()["session"]["status"], "closed")


if __name__ == "__main__":
    unittest.main()
