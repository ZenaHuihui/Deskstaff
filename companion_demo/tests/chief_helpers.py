"""Shared harness for Chief of Staff HTTP/service tests."""
from __future__ import annotations

import json
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from companion.agent import CompanionService
from companion.chief import ChiefService
from companion.config import PROJECT_ROOT, deep_merge, load_config
from companion.demo_agent import DemoResearchAgent
from companion.server import create_server


class ChiefHarness:
    def __init__(self, config_name="chief.mock.json"):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "chief.db"
        self.data_dir = Path(self.tmp.name) / "artifacts"
        config = load_config(PROJECT_ROOT / "config" / config_name)
        config = deep_merge(config, {
            "agent": {"mock_initial_delay_ms": 0, "mock_chunk_delay_ms": 0},
            "chief": {
                "external_poll_interval_ms": 60,
                "external_timeout_seconds": 8,
                "data_dir": str(self.data_dir),
                "persona_dir": str(Path(self.tmp.name) / "personas"),
                "approval_ttl_seconds": 3600,
            },
        })
        config["storage"]["db_path"] = str(self.db_path)
        self.config = config
        self.legacy = CompanionService(config, db_path=self.db_path, seed=False, create_fresh_session=False)
        self.chief = ChiefService(config, self.legacy.store, self.legacy.memory, db_path=self.db_path)
        self.httpd = create_server(self.legacy, host="127.0.0.1", port=0, chief=self.chief, demo_agent=DemoResearchAgent())
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def request(self, method: str, path: str, body=None, timeout: float = 15.0, headers=None):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        merged = {"Content-Type": "application/json"} if body is not None else {}
        merged.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, headers=merged, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                raw = response.read()
                ctype = response.headers.get("Content-Type", "")
                if "application/json" in ctype:
                    return response.status, json.loads(raw.decode("utf-8"))
                return response.status, raw.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            with exc:
                raw = exc.read().decode("utf-8", errors="replace")
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, raw

    def wait_task(self, task_id: str, timeout: float = 8.0, until=None):
        terminal = {"COMPLETED", "FAILED", "CANCELED", "EXPIRED", "GATE_DENIED"}
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            code, payload = self.request("GET", f"/api/chief/tasks/{task_id}")
            assert code == 200, payload
            task = payload["task"]
            last = task
            if until is not None and until(task):
                return task
            if until is None and task["state"] in terminal:
                return task
            time.sleep(0.05)
        raise AssertionError(f"task {task_id} did not finish in {timeout}s; last state={last and last.get('state')}")

    def close(self):
        self.httpd.stop_event.set()
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.chief.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.legacy.close()
        except Exception:  # noqa: BLE001
            pass
        self.tmp.cleanup()
