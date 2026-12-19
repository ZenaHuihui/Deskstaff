"""Integration tests for the local WS adapter, Chief HTTP routes and Qwen wire format."""
import io
import json
import os
import threading
import unittest
from unittest.mock import patch

from companion.hackson_model import AXES
from companion.model_adapters import GenerationCancelled
from services.qwen_embedding import MODEL, parse_request
from tests.chief_helpers import ChiefHarness


class FakeWorker:
    def __init__(self):
        self.sent = []
        self.chunks = iter(["蓝", "莓"])
        self.closed = False

    def send_json(self, body):
        self.sent.append(body)

    def recv_text(self, deadline, cancel_event):
        last = self.sent[-1]
        if last["op"] == "start":
            return json.dumps(dict(event="ready", personality=last.get("personality"), steering={"layer": 24}))
        if last["op"] == "push":
            return '{"event":"ack"}'
        text = next(self.chunks, None)
        return json.dumps(dict(event="delta", text=text) if text else
                          dict(event="done", first_text_ms=162, finish_ms=230, injection_steps=2))

    def send_close(self):
        pass

    def close(self):
        self.closed = True


class HacksonTests(unittest.TestCase):
    def setUp(self):
        self.app = ChiefHarness("chief.n1x.json")
        self.addCleanup(self.app.close)
        self.app.chief.realtime_adapter.stream_url = None
        self.worker = FakeWorker()
        connection = patch("companion.hackson_model.connect_websocket", return_value=self.worker)
        self.connect = connection.start()
        self.addCleanup(connection.stop)

    def test_inference_metrics_are_local_and_filtered(self):
        url = "/api/chief/dashboard/metrics/inference"
        row = dict(mode="duplex", inputs=["文字", "音频"], client="private", text="private",
                   steps=14, perf=dict(tts_ms=30, extra="private"))
        raw = dict(time=1234, engine={"backend":"w4","pid":42}, totals={"busy":3}, active=row,
                   samples=[{"gpu":i} for i in range(50)], recent=[row]*45)
        with patch("companion.inference_metrics.HTTPConnection") as conn:
            response = conn.return_value.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps(raw).encode()
            code, data = self.app.request("GET", url + "?url=http://example.invalid")
            conn.assert_called_with("127.0.0.1", 8765, timeout=2)
            conn.return_value.request.assert_called_once_with("GET", "/metrics.json")
            self.assertEqual(code, 200)
            self.assertTrue(data["ok"])
            self.assertEqual(data["active"]["steps"], 14)
            self.assertEqual(data["active"]["perf"], {"tts_ms":30})
            self.assertEqual(len(data["recent"]), 40)
            self.assertEqual(len(data["samples"]), 31)
            self.assertNotIn("private", str(data))
            self.assertNotIn("pid", data["engine"])
            response.status = 302
            self.assertFalse(self.app.request("GET", url)[1]["ok"])
            response.status = 200
            response.read.return_value = b"{}"
            self.assertFalse(self.app.request("GET", url)[1]["ok"])

    def test_stream_and_profile_override(self):
        profile = dict.fromkeys(AXES, 0.57)
        code, body = self.app.request("POST", "/api/chief/chat/stream",
                                      dict(message="你好", personality=profile, force_channel="chat"))
        self.assertEqual(code, 200)
        parts = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: ")]
        self.assertEqual([p["event"] for p in parts], ["delta", "delta", "done"])
        self.assertEqual(parts[-1]["reply"], "蓝莓")
        self.assertEqual(parts[-1]["inference"]["injection_steps"], 2)
        self.assertEqual(self.worker.sent[0]["personality"], profile)
        self.assertEqual(len(self.app.chief.list_messages("main")), 2)
        self.assertTrue(self.worker.closed)
        self.assertNotEqual(self.app.chief.system_status()["persona"]["active"]["personality"], profile)

    def test_short_sse(self):
        adapter = self.app.chief.realtime_adapter
        adapter.stream_url = "http://127.0.0.1:8766/v1/stream"
        profile = adapter.profiles["linyan"]
        events = [dict(event="ready",personality=profile), dict(event="delta",text="好"),
                  dict(event="done",injection_steps=1)]
        stream = io.BytesIO(b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events))
        with patch("companion.hackson_model.urllib.request.urlopen",return_value=stream) as send:
            context = {}
            self.assertEqual(list(adapter.stream([dict(role="user",content="你好")],context)), ["好"])
            self.assertEqual(context["inference"]["transport"], "sse")
            self.assertEqual(json.loads(send.call_args.args[0].data)["personality"], profile)
            self.connect.assert_not_called()

    def test_no_persona_prompts(self):
        prompts = []
        for pid in ("linyan", "adou", "chenmo"):
            prompts.append(self.app.chief.persona_engine.system_prompt(pid))
        self.assertEqual(len(set(prompts)), 1)
        self.app.chief.set_active_persona("adou")
        code, result = self.app.request("POST", "/api/chief/chat", {"message": "你好"})
        self.assertEqual(code, 200)
        self.assertEqual(result["inference"]["personality"], self.app.config["model"]["profiles"]["adou"])
        text = "".join(p.get("text", "") for p in self.worker.sent)
        for forbidden in (*AXES, "ENFP", "幽默型", "阿豆"):
            self.assertNotIn(forbidden, text)

    def test_custom_persona_uses_named_vector_not_card_prompt(self):
        chief = self.app.chief
        spec = chief.persona_registry.export_spec("linyan")
        spec.update(id="test-helper", name="仅供卡片展示")
        spec["engine"]["persona_vector_id"] = "adou"
        persona = chief.save_custom_persona(spec)["persona"]
        self.assertEqual(persona["persona_engine"], "vector")
        self.assertEqual(persona["persona_vector_id"], "adou")
        chief.set_active_persona(spec["id"])
        code, result = self.app.request("POST", "/api/chief/chat", {"message": "你好"})
        self.assertEqual(code, 200, result)
        self.assertEqual(result["inference"]["personality"], self.app.config["model"]["profiles"]["adou"])
        self.assertNotIn(spec["name"], str(self.worker.sent))

    def test_unmapped_custom_card_accepts_explicit_vector(self):
        chief = self.app.chief
        spec = chief.persona_registry.export_spec("linyan")
        spec.update(id="unmapped-helper")
        chief.save_custom_persona(spec)
        active = chief.set_active_persona(spec["id"])["persona"]
        self.assertEqual(active["persona_vector_id"], "linyan")
        profile = dict.fromkeys(AXES, 0.63)
        code, result = self.app.request("POST", "/api/chief/chat", {"message": "你好", "personality": profile})
        self.assertEqual(code, 200, result)
        self.assertEqual(result["inference"]["personality"], profile)

    def test_offline_and_planner_are_neutral(self):
        for mode in ("plan", "memory"):
            worker = FakeWorker()
            self.connect.return_value = worker
            adapter = self.app.chief.realtime_adapter if mode == "plan" else self.app.legacy.offline_adapter
            list(adapter.stream([dict(role="user", content="任务" * 700)], {"chief_role": mode}))
            self.assertNotIn("personality", worker.sent[0])
            self.assertIn("push", [m["op"] for m in worker.sent])
            self.assertTrue(all(len(p.get("text", "")) <= 512 for p in worker.sent))

    def test_busy_before_first_token_returns_409(self):
        self.worker.recv_text = lambda *args: '{"event":"busy"}'
        code, data = self.app.request("POST", "/api/chief/chat/stream", {"message":"你好"})
        self.assertEqual(code, 409)
        self.assertEqual(data["error"]["code"], "model_busy")
        self.assertEqual(self.app.chief.list_messages("main"), [])
        self.assertTrue(self.worker.closed)

    def test_bad_profile_cannot_poison_history(self):
        for profile in (None, {}, {"openness": 1}, dict.fromkeys(AXES, True), dict.fromkeys(AXES, 1.1)):
            code, _ = self.app.request("POST", "/api/chief/chat", {"message":"你好","personality":profile})
            self.assertEqual(code, 400)
        self.connect.assert_not_called()
        self.assertFalse(self.app.chief.list_messages("main"))

    def test_health_checks_the_real_model_and_dimensions(self):
        with patch("companion.embeddings.urllib.request.urlopen") as get:
            for dim in (64,1024):
                get.return_value = io.BytesIO(json.dumps(dict(ready=True,model=MODEL,dimension=dim)).encode())
                self.assertEqual(self.app.legacy.embedding.service_ready(), dim == 1024)

    def test_no_remote_secrets_to_loopback(self):
        with patch.dict(os.environ, {"EMBEDDING_API_KEY":"sentinel", "SILICONFLOW_API_KEY":"other"}):
            self.assertEqual(self.app.legacy.embedding._resolve_key(), ("", "loopback"))

    def test_query_instruction_only_for_retrieval(self):
        with patch.object(self.app.legacy.embedding, "embed_batch", return_value=[[1.] + [0.] * 1023]) as embed:
            self.app.legacy.create_memory(dict(type="semantic", content="盆栽叫蓝莓", key="plant"))
            hits = self.app.chief.search_memory("花叫什么？")["hits"]
            self.assertEqual(hits[0]["key"], "plant")
            self.assertFalse(embed.call_args_list[0].args[0][0].startswith("Instruct:"))
            self.assertTrue(embed.call_args_list[-1].args[0][0].startswith("Instruct:"))

    def test_cancel_before_connect(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(GenerationCancelled):
            list(self.app.chief.realtime_adapter.stream([], {}, event))
        self.connect.assert_not_called()

    def test_dashboard_role_vector_memory_and_stale_browser(self):
        request = self.app.request
        base = "/api/chief/dashboard"
        route = base + "/personas/sec_su_humor"
        traits = dict(openness=80, conscientiousness=85, extraversion=35,
                      agreeableness=95, emotionalStability=90)
        profile = request("POST", route + "/hire", dict(
            traits_vector=traits, preferences={"callName": "小李"}))[1]["profile"]
        self.assertEqual(self.app.chief.get_active_persona_id(), "sec_su_humor")
        interaction = dict(generation=profile["generation"], event_id="msg1")
        msg = dict(message="记住我养了一只叫蓝莓的猫", personality=dict.fromkeys(AXES, .01),
                   interaction=interaction, force_channel="chat")
        with patch.object(self.app.legacy.embedding, "embed_batch", return_value=[[1.] + [0.] * 1023]):
            code, result = request("POST", "/api/chief/chat", msg)
            self.assertEqual(code, 200, result)
            self.assertEqual(result["persona_id"], "sec_su_humor")
            self.assertEqual(result["inference"]["personality"]["extraversion"], .35)
            self.assertEqual(result["remembered"], "created")
            recall = request("POST", base + "/interaction", dict(generation=profile["generation"],
                             event_id="msg2", kind="supplement", text="我的猫叫什么？"))[1]
            self.assertIn("蓝莓", str(recall["hits"]))
        traits["extraversion"] = 75
        update = dict(traits_vector=traits, generation=profile["generation"])
        self.assertEqual(request("PATCH", route + "/traits", update)[0], 200)
        self.assertEqual(request("PATCH", route + "/traits", update)[0], 400)
        self.assertEqual(request("POST", "/api/chief/chat/stream", msg)[0], 400)

    def test_completed_task_retries_do_not_count_twice(self):
        request = self.app.request
        base = "/api/chief/dashboard"
        traits = dict(openness=80, conscientiousness=85, extraversion=35,
                      agreeableness=95, emotionalStability=90)
        request("POST", base + "/personas/sec_su_humor/hire", dict(
            traits_vector=traits, preferences={"callName": "小李"}))
        for target in (85, 86):
            item = request("POST", base + "/tasks", dict(title="检查", status="active"))[1]["item"]
            for _ in range(2):
                profile = request("PATCH", base + "/tasks/" + item["id"], dict(status="done"))[1]["profile"]
                self.assertEqual(profile["traits_vector"]["conscientiousness"], target)

    def test_idle_dialogue_only_commits_an_assistant_turn(self):
        base = '/api/chief/dashboard'
        request = self.app.request
        traits = dict(openness=80, conscientiousness=85, extraversion=35,
                      agreeableness=95, emotionalStability=90)
        profile = request('POST', base+'/personas/sec_su_humor/hire', dict(
            traits_vector=traits, preferences={'callName':'测试'}))[1]['profile']
        body = dict(generation=profile['generation'])
        route = base+'/proactive'
        self.assertEqual(request('PATCH', base+'/preferences', {'proactiveSeconds':1})[0],400)
        request('PATCH', base+'/preferences', {'proactiveEnabled':False})
        self.assertTrue(request('POST', route, body)[1]['skipped'])
        request('PATCH', base+'/preferences', {'proactiveEnabled':True})
        draft = request('POST', route, body)[1]
        self.assertIn('ticket', draft)
        self.assertEqual(self.app.chief.list_messages('main'), [])
        result = request('POST', route, dict(body, ticket=draft['ticket']))[1]
        self.assertEqual(result['reply'], '蓝莓')
        self.assertEqual(result['inference']['personality']['extraversion'],.35)
        self.assertTrue(request('POST', route, dict(body,ticket=draft['ticket']))[1]['skipped'])
        self.assertTrue(request('POST', route, body)[1]['skipped'])
        rows = self.app.chief.list_messages('main')
        self.assertEqual([row['role'] for row in rows],['assistant'])
        self.assertEqual(rows[0]['meta']['channel'],'proactive')
        self.assertEqual(request('GET',base+'/state')[1]['traits_vector'],traits)

    def test_proactive_draft_expires_when_user_returns_and_history_is_recent(self):
        request = self.app.request
        base = '/api/chief/dashboard'
        traits = dict(openness=75,conscientiousness=65,extraversion=55,agreeableness=55,emotionalStability=60)
        profile = request('POST', base+'/personas/sec_su_humor/hire', dict(
            traits_vector=traits, preferences={'callName':'测试'}))[1]['profile']
        route = base+'/proactive'
        body = dict(generation=profile['generation'])
        draft = request('POST', route, body)[1]
        for i in range(18):
            self.app.chief._add_message('main','user', str(i), 'sec_su_humor')
        self.assertTrue(request('POST', route, dict(body,ticket=draft['ticket']))[1]['skipped'])
        self.assertEqual([m['content'] for m in self.app.chief.list_messages('main',limit=3)],['15','16','17'])

    def test_dashboard_hire_save_and_reset(self):
        base = "/api/chief/dashboard"
        traits = dict(openness=80, conscientiousness=85, extraversion=35,
                      agreeableness=95, emotionalStability=90)
        request = self.app.request
        self.assertFalse(request("GET", base + "/state")[1]["onboarded"])
        route = base + "/personas/staff-a"
        self.assertEqual(request("POST", route + "/hire", dict(
            traits_vector=traits, preferences={"callName": "A"}))[0], 200)
        self.assertEqual(request("PATCH", route + "/traits", {"traits_vector": {}})[0], 400)
        traits["extraversion"] = 110
        self.assertEqual(request("PATCH", route + "/traits", {"traits_vector": traits})[0], 400)
        self.assertEqual(request("GET", base + "/state")[1]["traits_vector"]["extraversion"], 35)
        traits["extraversion"] = 70
        self.assertEqual(request("PATCH", route + "/traits", {"traits_vector": traits})[0], 200)
        self.assertEqual(request("PATCH", base + "/preferences", {"petEdge": "left"})[0], 200)
        state = request("GET", base + "/state")[1]
        self.assertEqual(state["traits_vector"], traits)
        self.assertEqual(state["preferences"], {"callName": "A", "petEdge": "left"})
        self.assertTrue(state["onboarded"])
        self.assertEqual(request("POST", base + "/state/reset")[0], 200)
        self.assertFalse(request("GET", base + "/state")[1]["onboarded"])

    def test_interview_vector_and_history_isolation(self):
        code, data = self.app.request("POST", "/api/chief/dashboard/interview", dict(
            message="你会怎么帮忙？", traits_vector=dict(openness=80, conscientiousness=85,
            extraversion=35, agreeableness=95, emotionalStability=90)))
        self.assertEqual(code, 200, data)
        self.assertEqual(data["reply"], "蓝莓")
        self.assertEqual(self.worker.sent[0]["personality"], dict(
            openness=.8, conscientiousness=.85, extraversion=.35, agreeableness=.95, emotional_stability=.9))
        self.assertEqual(self.app.request("GET", "/api/chief/dashboard/sessions/latest")[1]["messages"], [])

    def test_dashboard_memory_search_mute_and_delete(self):
        base = "/api/chief/dashboard/memory"
        request = self.app.request
        with patch.object(self.app.legacy.embedding, "embed_batch", return_value=[[1.] + [0.] * 1023]):
            self.assertEqual(request("GET", base)[1]["items"], [])
            code, data = request("POST", base, dict(layer="persona", content="用户不喜欢追问"))
            self.assertEqual(code, 200, data)
            url = base + "/" + data["item"]["id"]
            self.assertEqual(request("GET", base + "?q=question")[1]["items"][0]["layer"], "persona")
            self.assertEqual(request("PATCH", url, {"muted": True})[0], 200)
            self.assertFalse(request("GET", base + "?q=question")[1]["items"])
            self.assertTrue(request("GET", base)[1]["items"][0]["muted"])
            self.assertEqual(request("PATCH", url, {"muted": False, "content": "用户喜欢简洁回答"})[0], 200)
            self.assertEqual(request("GET", base + "?q=question")[1]["items"][0]["content"], "用户喜欢简洁回答")
            self.assertEqual(request("DELETE", url)[0], 200)
            self.assertFalse(request("GET", base)[1]["items"])

    def test_manual_board_and_policy(self):
        base = "/api/chief/dashboard"
        request = self.app.request
        result = request("POST", base + "/tasks", dict(title="核对资料", status="draft"))[1]
        url = base + "/tasks/" + result["item"]["id"]
        self.assertEqual(request("PATCH", url, {"status": "blocked"})[0], 400)
        self.assertEqual(request("PATCH", url, {"status": "active"})[0], 200)
        self.assertEqual(request("PATCH", url, {"status": "blocked"})[0], 400)
        self.assertEqual(request("PATCH", url, {"status": "blocked", "blockedReason": "缺图"})[0], 200)
        self.assertEqual(request("GET", base + "/tasks?status=blocked")[1]["items"][0]["blockedReason"], "缺图")
        self.assertEqual(request("DELETE", url)[0], 200)
        self.assertFalse(request("GET", base + "/tasks")[1]["items"])
        self.assertEqual(request("PATCH", base + "/policy", {"network_policy": "deny"})[0], 200)
        self.assertEqual(request("GET", base + "/policy")[1]["network_policy"], "deny")

    def test_visual_name_uses_only_current_frame(self):
        session = self.app.chief._resolve_session(None)
        self.app.chief._add_message(session["id"], "assistant", "这个人叫小暖", session["persona_id"])
        with patch.object(self.app.chief.memory, "retrieve") as retrieve:
            code, result = self.app.request("POST", "/api/chief/chat", dict(
                message="屏幕上是谁？", image="data:image/jpeg;base64,/9j/2Q==", image_source="screen"))
            self.assertEqual(code, 200, result)
            retrieve.assert_not_called()
        sent = "".join(packet.get("text", "") for packet in self.worker.sent)
        self.assertIn("当前共享屏幕", sent)
        self.assertIn("无法确认姓名", sent)
        self.assertNotIn("小暖", sent)
        self.assertIn("personality", self.worker.sent[0])

    def test_image_source_validation(self):
        for source in ("camera", "other", ["both"]):
            code, _ = self.app.request("POST", "/api/chief/chat", dict(
                message="这个人是谁", image_source=source,
                image=None if source=="camera" else "data:image/jpeg;base64,/9j/2Q=="))
            self.assertEqual(code, 400)
        self.assertEqual(self.worker.sent, [])

    def test_continue_uses_most_recent_code_even_after_a_stray_screen_answer(self):
        chief = self.app.chief
        main = chief._resolve_session(None)
        for n in range(16):
            chief._add_message(main["id"], "user", "旧话题" + str(n), main["persona_id"])
        for role, text in (("user", "用cpp写快速排序"), ("assistant", "```cpp\nvoid quickSort() {"),
                           ("user", "继续"), ("assistant", "当前屏幕显示为聊天界面")):
            chief._add_message(main["id"], role, text, main["persona_id"])
        code, _ = self.app.request("POST", "/api/chief/chat", {"message":"继续"})
        self.assertEqual(code, 200)
        payload = "".join(packet.get("text", "") for packet in self.worker.sent)
        self.assertIn("用cpp写快速排序", payload)
        self.assertIn("quickSort", payload)
        self.assertNotIn("当前屏幕显示", payload)
        self.assertNotIn("旧话题", payload)
        self.assertEqual(self.worker.sent[-1]["max_new_tokens"], 1024)
        self.assertEqual(chief.list_messages("main", limit=2)[0]["content"], "继续")

    def test_image_and_text(self):
        code, result = self.app.request("POST", "/api/chief/chat", dict(
            message="画面内容", image="data:image/jpeg;base64,/9j/2Q=="))
        self.assertEqual(code, 200, result)
        self.assertEqual(self.worker.sent[1], {"op": "push", "jpeg": "/9j/2Q=="})
        self.assertIn("画面内容", self.worker.sent[-1]["text"])
        self.assertNotIn("base64", str(self.app.chief.list_messages("main")))


class RequestTests(unittest.TestCase):
    def test_embedding_text(self):
        self.assertEqual(parse_request({"model": MODEL,"input":"文本"}), (["文本"], 1024))
        self.assertEqual(parse_request({"model": MODEL,"input":["短","更长"],"dimensions":64}), (["短","更长"],64))

    def test_embedding_validation(self):
        for body in ({"input": []}, {"input": [""]}, {"input": ["a"] * 33}, {"model": "wrong"},
                     {"dimensions": 0}, {"encoding_format": "base64"}, {"input": [1]}):
            with self.assertRaises(ValueError):
                parse_request({"input": "查询", "model": MODEL, **body})
