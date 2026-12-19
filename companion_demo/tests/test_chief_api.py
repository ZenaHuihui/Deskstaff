"""End-to-end API tests for the Chief of Staff demo (mock model + hash embedding)."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
import urllib.error
import urllib.request

from tests.chief_helpers import ChiefHarness


class ChiefApiTests(unittest.TestCase):
    def setUp(self):
        self.h = ChiefHarness()

    def tearDown(self):
        self.h.close()

    def test_console_bootstrap_and_status(self):
        code, html = self.h.request("GET", "/chief")
        self.assertEqual(code, 200)
        self.assertIn("幕僚", html)
        self.assertIn("/assets/chief.js", html)
        self.assertIn("开发者控制台", html)
        code, css = self.h.request("GET", "/assets/chief.css")
        self.assertEqual(code, 200)
        code, js = self.h.request("GET", "/assets/chief.js")
        self.assertEqual(code, 200)
        self.assertIn("sendMainChat", js)
        self.assertIn("toggleDuplexMic", js)
        self.assertIn("toggleDuplexVideoCapture", js)
        self.assertIn('id="duplex-mic-btn"', html)
        self.assertIn('id="duplex-cam-btn"', html)
        self.assertIn('id="duplex-screen-btn"', html)
        self.assertIn('id="duplex-capture-preview"', html)
        self.assertIn('id="duplex-sensor-bar"', html)
        self.assertIn('id="duplex-capture-interval" type="number" min="200" max="5000" value="1000"', html)
        self.assertIn('id="duplex-live-video"', html)
        self.assertIn("ensureDuplexSessionForSensor", js)
        self.assertIn("video 通道必须同时开启音频输入", js)
        self.assertIn('/assets/chief-debug.js', html)
        self.assertIn('data-tab="debug"', html)

        # /chief/debug is an alias of the same single-page console (auto-opens the Debug tab)
        code, debug_html = self.h.request("GET", "/chief/debug")
        self.assertEqual(code, 200)
        self.assertIn("后台调试台", debug_html)
        self.assertIn('id="view-debug"', debug_html)
        self.assertIn("/assets/chief-debug.js", debug_html)
        self.assertIn("开启麦克风采集", debug_html)
        code, debug_js = self.h.request("GET", "/assets/chief-debug.js")
        self.assertEqual(code, 200)
        self.assertIn("startMicCapture", debug_js)
        self.assertIn("sendHttpConsole", debug_js)
        self.assertIn("window.ChiefDebug", debug_js)
        code, debug_css = self.h.request("GET", "/assets/chief.css")
        self.assertEqual(code, 200)
        self.assertIn(".dbg-event-list", debug_css)
        code, gone = self.h.request("GET", "/assets/chief-debug.css")
        self.assertEqual(code, 404)

        code, boot = self.h.request("GET", "/api/chief/bootstrap")
        self.assertEqual(code, 200)
        self.assertEqual(boot["status"]["service"], "chief-of-staff-demo")
        self.assertEqual(len(boot["personas"]), 3)
        self.assertEqual(boot["status"]["persona"]["engine"], "prompt")
        self.assertEqual(boot["status"]["model"]["provider"], "mock")
        self.assertEqual(boot["status"]["embedding"]["provider"], "hash")
        self.assertGreaterEqual(len(boot["memories"]), 4)
        self.assertEqual(len(boot["agents"]), 1)
        self.assertEqual(boot["agents"][0]["trust"], "local_demo")
        self.assertEqual(boot["agents"][0]["protocol_binding"], "JSONRPC")
        self.assertEqual(boot["agents"][0]["protocol_version"], "1.0")
        self.assertEqual(boot["agents"][0]["skills"][0]["id"], "public-research")

        code, health = self.h.request("GET", "/api/chief/health")
        self.assertEqual(code, 200)
        self.assertTrue(health["ok"])
        self.assertEqual(health["model_provider"], "mock")
        self.assertEqual(health["active_persona"], "linyan")

        code, card = self.h.request("GET", "/demo-agent/.well-known/agent-card.json")
        self.assertEqual(code, 200)
        self.assertEqual(card["supportedInterfaces"][0]["protocolBinding"], "JSONRPC")
        self.assertEqual(card["supportedInterfaces"][0]["protocolVersion"], "1.0")
        self.assertTrue(card["supportedInterfaces"][0]["url"].endswith("/demo-a2a"))

    def test_connection_aborted_noise_is_suppressed(self):
        buf = io.StringIO()
        try:
            raise ConnectionAbortedError(10053, "你的主机中的软件中止了一个已建立的连接")
        except ConnectionAbortedError:
            with contextlib.redirect_stderr(buf):
                self.h.httpd.handle_error(None, ("127.0.0.1", 0))
        self.assertEqual(buf.getvalue(), "")

    def test_external_client_contract_and_local_cors(self):
        code, contract = self.h.request("GET", "/api/chief/client-contract")
        self.assertEqual(code, 200)
        self.assertEqual(contract["service"], "chief-of-staff-backend")
        self.assertEqual(contract["version"], "0.3.0")
        self.assertIn("external user-facing", contract["audience"])
        self.assertIn("developer console", contract["audience"])
        paths = {(ep["method"], ep["path"]) for ep in contract["endpoints"]}
        for expected in (
            ("POST", "/api/chief/chat"),
            ("GET", "/api/chief/personas/schema"),
            ("POST", "/api/chief/realtime/sessions"),
            ("PATCH", "/api/chief/realtime/sessions/{id}/inputs"),
            ("POST", "/api/chief/realtime/sessions/{id}/input/append"),
            ("GET", "/api/chief/realtime/sessions/{id}/stream?after=0"),
            ("POST", "/api/chief/realtime/sessions/{id}/close"),
            ("GET", "/api/chief/stream"),
        ):
            self.assertIn(expected, paths)
        self.assertEqual(contract["realtime"]["audio_input"]["sample_rate"], 16000)
        self.assertEqual(contract["realtime"]["audio_output"]["sample_rate"], 24000)
        self.assertTrue(contract["base_url"].startswith("http://127.0.0.1:"))

        # preflight from a local web/Hosted client origin is allowed
        req = urllib.request.Request(self.h.base + "/api/chief/health", method="OPTIONS",
                                     headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 204)
            self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "http://localhost:3000")
            self.assertIn("PATCH", resp.headers.get("Access-Control-Allow-Methods", ""))
            self.assertIn("Last-Event-ID", resp.headers.get("Access-Control-Allow-Headers", ""))

        # actual request from loopback and Tauri origins gets ACAO; public origins do not
        for origin in ("http://127.0.0.1:5173", "tauri://localhost", "http://tauri.localhost"):
            req = urllib.request.Request(self.h.base + "/api/chief/health", headers={"Origin": origin})
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), origin)
        req = urllib.request.Request(self.h.base + "/api/chief/health", headers={"Origin": "https://evil.example"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertIsNone(resp.headers.get("Access-Control-Allow-Origin"))

    def test_prompt_persona_switch_and_trial_isolation(self):
        # default prompt persona: 林砚
        code, res = self.h.request("POST", "/api/chief/chat", {"message": "你好"})
        self.assertEqual(code, 200)
        self.assertEqual(res["channel"], "chat")
        self.assertEqual(res["persona_id"], "linyan")
        self.assertIn("在。先说要紧", res["reply"])

        # switch active persona -> 阿豆
        code, sw = self.h.request("POST", "/api/chief/personas/active", {"persona_id": "adou"})
        self.assertEqual(code, 200)
        self.assertEqual(sw["active_persona_id"], "adou")
        code, res = self.h.request("POST", "/api/chief/chat", {"message": "你好"})
        self.assertEqual(res["persona_id"], "adou")
        self.assertIn("在的在的", res["reply"])
        code, main_before = self.h.request("GET", "/api/chief/sessions/main")
        main_count = len(main_before["messages"])
        code, mem_before = self.h.request("GET", "/api/chief/memories")
        mem_count = len(mem_before["memories"])

        # start trial for 陈默, separate session; no long-term memory writes; no task creation
        code, trial = self.h.request("POST", "/api/chief/personas/trials", {"persona_id": "chenmo"})
        self.assertEqual(code, 201)
        trial_id = trial["trial"]["id"]
        self.assertTrue(trial_id.startswith("trial_"))
        code, tr = self.h.request("POST", "/api/chief/chat", {"message": "如果我把方案写砸了，你会怎么说？", "session_id": trial_id})
        self.assertEqual(code, 200)
        self.assertEqual(tr["persona_id"], "chenmo")
        self.assertEqual(tr["channel"], "chat")
        code, tr_task = self.h.request("POST", "/api/chief/chat", {"message": "帮我把竞品资料整理成对比表", "session_id": trial_id})
        self.assertEqual(tr_task["channel"], "chat")  # trial is dry-run, never creates a task
        code, main_after = self.h.request("GET", "/api/chief/sessions/main")
        self.assertEqual(len(main_after["messages"]), main_count)  # main untouched
        code, mem_after = self.h.request("GET", "/api/chief/memories")
        self.assertEqual(len(mem_after["memories"]), mem_count)  # no memory writes in trial

        # eliminate -> cascade delete messages + session, memories unchanged
        code, removed = self.h.request("POST", f"/api/chief/personas/trials/{trial_id}/eliminate", {})
        self.assertEqual(code, 200)
        self.assertTrue(removed["deleted"])
        self.assertGreaterEqual(removed["deleted_messages"], 4)
        code, missing = self.h.request("GET", f"/api/chief/sessions/{trial_id}/messages")
        self.assertEqual(code, 404)
        code, mem_end = self.h.request("GET", "/api/chief/memories")
        self.assertEqual(len(mem_end["memories"]), mem_count)

        # new trial + adopt -> active persona becomes the candidate
        code, trial2 = self.h.request("POST", "/api/chief/personas/trials", {"persona_id": "linyan"})
        trial2_id = trial2["trial"]["id"]
        self.h.request("POST", "/api/chief/chat", {"message": "你好", "session_id": trial2_id})
        code, adopted = self.h.request("POST", f"/api/chief/personas/trials/{trial2_id}/adopt", {})
        self.assertEqual(code, 200)
        self.assertEqual(adopted["active_persona_id"], "linyan")
        code, personas = self.h.request("GET", "/api/chief/personas")
        active = [p for p in personas["personas"] if p["active"]][0]
        self.assertEqual(active["id"], "linyan")
        self.assertEqual(active["persona_engine"], "prompt")
        self.assertIsNone(active["persona_vector_id"])

    def test_local_task_runs_to_completion_and_writes_artifact(self):
        code, res = self.h.request("POST", "/api/chief/chat", {"message": "帮我把这份会议纪要整理成待办清单，按优先级列出三条。"})
        self.assertEqual(code, 200)
        self.assertEqual(res["channel"], "task")
        task_id = res["task"]["id"]
        task = self.h.wait_task(task_id)
        self.assertEqual(task["state"], "COMPLETED", task.get("error"))
        self.assertEqual([s["capability"] for s in task["steps"]], ["local.summarize", "local.commit"])
        self.assertTrue(all(s["state"] == "COMPLETED" for s in task["steps"]))
        self.assertEqual(task["planner_source"], "model")
        local = [a for a in task["artifacts"] if a["source"] == "local"]
        self.assertEqual(len(local), 1)
        self.assertEqual(local[0]["trust"], "LOCAL_TRUSTED")
        self.assertTrue((self.h.data_dir / local[0]["name"]).is_file())
        self.assertIn("幕僚交付", task["result_text"])
        # local-only task must not produce any external job or egress audit record
        self.assertEqual(task["jobs"], [])
        code, audit = self.h.request("GET", "/api/chief/audit")
        self.assertEqual(audit["audits"], [])
        # task report is appended to main conversation
        code, main = self.h.request("GET", "/api/chief/sessions/main")
        self.assertTrue(any(m["meta"].get("channel") == "task_report" and m["meta"].get("task_id") == task_id for m in main["messages"]))

    def test_workspace_approval_is_bound_to_task(self):
        request = self.h.request
        msg = "帮我把这三家竞品最近的公开发布查一下，整理成对比表，下午开会要用。"
        task = request("POST", "/api/chief/chat", {"message": msg})[1]["task"]
        url = "/api/chief/dashboard/managed/" + task["id"]
        code, detail = request("GET", url)
        self.assertEqual(code, 200, detail)
        self.assertEqual(detail["state"], "AWAITING_APPROVAL")
        self.assertEqual(detail["approval"]["payload"]["query"], msg)
        self.assertEqual(request("POST", url, dict(action="reject", approval_id="wrong"))[0], 400)
        action = dict(action="reject", approval_id=detail["approval"]["id"])
        self.assertEqual(request("POST", url, action)[1]["state"], "GATE_DENIED")
        self.assertEqual(request("POST", url, action)[0], 400)
        self.assertEqual(self.h.chief.get_task(task["id"])["jobs"], [])

    def test_research_task_approval_reject_approve_and_grant_reuse(self):
        message = "帮我把这三家竞品最近的公开发布查一下，整理成对比表，下午开会要用。"
        # 1) first task waits for approval, shows minimal payload, no job dispatched yet
        code, res = self.h.request("POST", "/api/chief/chat", {"message": message})
        self.assertEqual(code, 200)
        task1_id = res["task"]["id"]
        self.assertEqual(res["task"]["state"], "AWAITING_APPROVAL")
        approvals = res["task"]["approvals"]
        self.assertEqual(len(approvals), 1)
        approval = approvals[0]
        self.assertEqual(set(approval["payload_preview"]["payload"].keys()), {"query", "constraints", "schemaVersion"})
        self.assertEqual(approval["payload_preview"]["payload"]["query"], message)
        self.assertEqual(res["task"]["jobs"], [])
        code, audit = self.h.request("GET", "/api/chief/audit")
        self.assertEqual([a["decision"] for a in audit["audits"]], ["awaiting_approval"])

        # reject -> GATE_DENIED, never dispatched
        code, rejected = self.h.request("POST", f"/api/chief/approvals/{approval['id']}/reject", {"reason": "不外发"})
        self.assertEqual(code, 200)
        self.assertEqual(rejected["task"]["state"], "GATE_DENIED")
        self.assertEqual(rejected["task"]["jobs"], [])
        code, audit = self.h.request("GET", "/api/chief/audit")
        self.assertEqual([a["decision"] for a in audit["audits"]], ["deny", "awaiting_approval"])

        # 2) create again (new task) and approve -> full A2A lifecycle
        code, res = self.h.request("POST", "/api/chief/chat", {"message": message})
        task2_id = res["task"]["id"]
        approval2 = res["task"]["approvals"][0]
        code, approved = self.h.request("POST", f"/api/chief/approvals/{approval2['id']}/approve", {})
        self.assertEqual(code, 200)
        task2 = self.h.wait_task(task2_id)
        self.assertEqual(task2["state"], "COMPLETED", task2.get("error"))
        self.assertEqual([s["capability"] for s in task2["steps"]], ["external.research", "local.summarize", "local.commit"])
        self.assertEqual(len(task2["jobs"]), 1)
        job = task2["jobs"][0]
        self.assertEqual(job["state"], "COMPLETED")
        self.assertEqual(job["remote_state"], "TASK_STATE_COMPLETED")
        self.assertEqual(job["agent_name"], "Research Agent（本地演示）")
        self.assertTrue(job["remote_task_id"])
        external = [a for a in task2["artifacts"] if a["source"] == "external"]
        local = [a for a in task2["artifacts"] if a["source"] == "local"]
        self.assertEqual(len(external), 1)
        self.assertEqual(external[0]["trust"], "UNTRUSTED_EXTERNAL")
        self.assertEqual(len(local), 1)
        self.assertIn("外部资料", task2["result_text"])
        self.assertIn("不可信外部数据", task2["result_text"])
        code, shares = self.h.request("GET", "/api/chief/grants")
        self.assertEqual(len([g for g in shares["grants"] if g["active"]]), 1)
        code, audit = self.h.request("GET", "/api/chief/audit")
        self.assertTrue(audit["chain"]["ok"])
        self.assertIn("allow", [a["decision"] for a in audit["audits"]])

        # 3) same agent + skill within grant -> no new approval, auto dispatched and completed
        code, res = self.h.request("POST", "/api/chief/chat", {"message": "再帮我查一下另外两款竞品的公开资料，整理成对比表。"})
        task3_id = res["task"]["id"]
        self.assertNotEqual(res["task"]["state"], "AWAITING_APPROVAL")
        self.assertEqual(res["task"]["approvals"], [])
        task3 = self.h.wait_task(task3_id)
        self.assertEqual(task3["state"], "COMPLETED", task3.get("error"))
        self.assertEqual(len(task3["approvals"]), 0)

        # 4) pending approval can be canceled
        code, shares = self.h.request("GET", "/api/chief/grants")
        for grant in shares["grants"]:
            self.h.request("POST", f"/api/chief/grants/{grant['id']}/revoke", {})
        code, res = self.h.request("POST", "/api/chief/chat", {"message": "帮我查一下最新的竞品公开资料。"})
        pending_task = res["task"]["id"]
        self.assertEqual(res["task"]["state"], "AWAITING_APPROVAL")
        code, canceled = self.h.request("POST", f"/api/chief/tasks/{pending_task}/cancel", {})
        self.assertEqual(code, 200)
        self.assertEqual(canceled["task"]["state"], "CANCELED")
        self.assertEqual(canceled["task"]["approvals"][0]["state"], "canceled")

    def test_egress_gate_redacts_canary_and_audit_chain_detects_tampering(self):
        canary = "CANARY-X9K2"
        phone = "13800138000"
        path = "C" + ":" + "\\Users\\me\\secret.docx"
        message = f"帮我对比竞品公开资料，顺便联系 {phone}，参考 {path}，编号 {canary}。"
        code, res = self.h.request("POST", "/api/chief/chat", {"message": message})
        self.assertEqual(code, 200)
        self.assertEqual(res["task"]["state"], "AWAITING_APPROVAL")
        approval = res["task"]["approvals"][0]
        preview_text = json.dumps(approval["payload_preview"], ensure_ascii=False)
        for secret in (canary, phone, path):
            self.assertNotIn(secret, preview_text)
        for kind in ("canary", "phone_cn", "local_path"):
            self.assertIn(kind, approval["payload_preview"]["redaction_hits"])
        approved_task_id = res["task"]["id"]
        self.h.request("POST", f"/api/chief/approvals/{approval['id']}/approve", {})
        task = self.h.wait_task(approved_task_id)
        self.assertEqual(task["state"], "COMPLETED", task.get("error"))
        code, audit = self.h.request("GET", "/api/chief/audit")
        audit_text = json.dumps(audit, ensure_ascii=False)
        for secret in (canary, phone, path):
            self.assertNotIn(secret, audit_text)
        self.assertTrue(audit["chain"]["ok"])
        # tamper with one audit row directly -> hash chain verification must fail
        with self.h.chief.lock:
            self.h.chief.conn.execute("UPDATE chief_egress_audit SET decision='deny' WHERE id=(SELECT MIN(id) FROM chief_egress_audit)")
            self.h.chief.conn.commit()
        code, audit2 = self.h.request("GET", "/api/chief/audit")
        self.assertFalse(audit2["chain"]["ok"])
        self.assertTrue(audit2["chain"]["broken_ids"])

    def test_memory_search_and_consolidate(self):
        # seeded memory retrieval (hash embedding, low threshold in mock config)
        code, result = self.h.request("POST", "/api/chief/memory/search", {"query": "我汇报时喜欢什么风格？"})
        self.assertEqual(code, 200)
        self.assertGreaterEqual(result["count"], 1)
        self.assertIn("结论", result["hits"][0]["content"])
        # chat about a preference, then offline consolidation adds a memory
        self.h.request("POST", "/api/chief/chat", {"message": "我习惯在每天晚上九点整理第二天要做的事情。"})
        code, before = self.h.request("GET", "/api/chief/memories")
        count_before = len(before["memories"])
        code, cons = self.h.request("POST", "/api/chief/memory/consolidate", {})
        self.assertEqual(code, 200)
        self.assertIn("summary", cons)
        code, after = self.h.request("GET", "/api/chief/memories")
        self.assertGreaterEqual(len(after["memories"]), count_before)
        # embedding probe works against the hash baseline
        code, probe = self.h.request("POST", "/api/chief/system/probe", {})
        self.assertEqual(code, 200)
        self.assertTrue(probe["ok"])
        self.assertEqual(probe["embedding"]["dimension"], 256)


if __name__ == "__main__":
    unittest.main()
