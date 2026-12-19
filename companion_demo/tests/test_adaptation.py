import base64
import unittest
from unittest.mock import patch

from companion.adaptation import extract_fact, signals
from companion.call_asr import transcribe
from tests.chief_helpers import ChiefHarness

START = dict(openness=70, conscientiousness=70, extraversion=80, agreeableness=75, emotionalStability=85)
BASE = "/api/chief/dashboard"


class AdaptationTests(unittest.TestCase):
    def setUp(self):
        self.app = ChiefHarness("chief.n1x.json")
        self.addCleanup(self.app.close)
        embed = patch.object(self.app.legacy.embedding, "embed_batch", return_value=[[1.] + [0.] * 1023])
        embed.start()
        self.addCleanup(embed.stop)
        self.gen = self.post("/personas/demo/hire", traits_vector=START,
                             preferences={"callName": "测试"})["profile"]["generation"]

    def post(self, path, **body):
        code, result = self.app.request("POST", BASE + path, body)
        self.assertEqual(code, 200, result)
        return result

    def event(self, eid, kind="chat", **body):
        return self.post("/interaction", generation=self.gen, event_id=str(eid), kind=kind, **body)

    def test_five_axes_and_deduplication(self):
        args = dict(text="换个思路，分步骤回答，简短一点，温柔一点，请冷静")
        result = self.event(1, **args)["profile"]
        self.assertEqual(list(result["traits_vector"].values()), [73,73,77,78,88])
        self.assertEqual(result, self.event(1, **args)["profile"])
        self.assertEqual(self.app.request("GET", BASE + "/state")[1]["traits_vector"], result["traits_vector"])
        self.assertNotIn("换个思路", str(result["changes"]))

    def test_behavior_and_bounds(self):
        self.assertEqual(self.event(1, "interrupt")["profile"]["traits_vector"], START)
        self.assertEqual(self.event(2, "interrupt")["profile"]["traits_vector"]["extraversion"], 79)
        for i in range(3, 16):
            profile = self.event(i, text="少说，简短点")["profile"]
        self.assertEqual(profile["traits_vector"]["extraversion"], 65)
        for i in range(16, 18):
            profile = self.event(i, "complete")["profile"]
        self.assertEqual(profile["traits_vector"]["conscientiousness"], 71)

    def test_generation_guard_and_switches(self):
        self.event(1, text="冷静")
        code, data = self.app.request("PATCH", BASE + "/personas/demo/traits", dict(traits_vector=START))
        self.assertEqual(code, 200)
        self.assertEqual(data["profile"]["changes"], [])
        self.assertEqual(self.app.request("POST", BASE + "/interaction",
                         dict(generation=self.gen, event_id="late", kind="chat", text="热情一点"))[0], 400)
        self.gen = data["profile"]["generation"]
        for field in ("learning", "call_memory"):
            data = self.app.request("PATCH", BASE + "/adaptation", {field: False, "generation":self.gen})[1]
            self.gen = data["profile"]["generation"]
        with patch("companion.dashboard.transcribe") as asr:
            self.assertEqual(self.event(2, "voice", pcm="unused")["profile"]["traits_vector"], START)
            asr.assert_not_called()

    def test_voice_fact_recalled_across_events_and_respects_mute(self):
        with patch("companion.dashboard.transcribe", return_value="请记住，我早晨爱喝豆浆。"):
            saved = self.event(1, "voice", pcm="test")["saved"]
        self.assertTrue(saved)
        query = dict(text="我早餐喝什么？")
        self.assertEqual(self.event(2, "supplement", **query)["hits"][0]["id"], saved)
        self.app.request("PATCH", BASE + "/memory/" + saved, {"muted":True})
        self.assertEqual(self.event(3, "supplement", **query)["hits"], [])
        self.assertIsNone(self.event(4, "supplement", text="请记住，我早晨爱喝豆浆。")["saved"])
        self.assertEqual(self.app.chief.list_messages("main"), [])

    def test_not_all_user_text_is_memory(self):
        for text in ("我喜欢咖啡吗？", "请记住密码是123456", "别记住我喜欢咖啡", "请记住，回答简短一点", "助手声称我爱吃糖"):
            self.assertFalse(extract_fact(text), text)
        self.assertFalse(signals("请翻译这段话，主动一点"))
        self.assertEqual(signals("请不要主动找我")[0][1], -3)
        for audio in ("xx", "not/base64!", base64.b64encode(bytes(41)).decode()):
            with self.assertRaises(ValueError):
                transcribe(audio)

    def test_degraded_retrieval_only_uses_matching_active_facts(self):
        mid = self.post("/memory", layer="semantic", content="我在窗台上养的盆栽叫青柚")["item"]["id"]
        self.post("/memory", layer="persona", content="窗台上的盆栽旁要主动一点")
        with patch.object(self.app.chief.memory, "retrieve", side_effect=RuntimeError("offline")):
            result = self.event("a", "supplement", text="窗台上的盆栽叫什么名字？")
            self.assertEqual(result["retrieval"], "local")
            self.assertEqual([item["id"] for item in result["hits"]], [mid])
            self.app.request("PATCH", BASE + "/memory/" + mid, {"muted": True})
            self.assertFalse(self.event("b", "supplement", text="窗台上的盆栽叫什么名字")["hits"])

    def test_memory_and_learning_can_be_switched_independently(self):
        data = self.app.request("PATCH", BASE + "/adaptation",
                                {"learning":False, "generation":self.gen})[1]
        self.gen = data["profile"]["generation"]
        self.assertEqual(self.event(1, "supplement", text="温柔一点")["profile"]["traits_vector"], START)
        self.assertTrue(self.event(2, "supplement", text="我喜欢吃芒果")["saved"])
        data = self.app.request("PATCH", BASE + "/adaptation",
                                {"learning":True, "call_memory":False, "generation":self.gen})[1]
        self.gen = data["profile"]["generation"]
        self.assertEqual(self.event(3, "supplement", text="温柔一点")["profile"]["traits_vector"]["agreeableness"],78)
        self.assertNotIn("saved", self.event(4, "supplement", text="我喜欢吃柚子"))

    def test_existing_hire_migrates_without_resetting_manual_sliders(self):
        import json
        original = {"staff_id":"demo", "onboarded":True, "traits_vector":START}
        self.app.chief._meta_set("dashboard.state", json.dumps(original))
        state = self.app.request("GET",BASE + "/state")[1]
        self.assertEqual(state["baseline"],START)
        self.assertEqual(state["traits_vector"],START)
        self.assertTrue(state["generation"])

    def test_avoid_inverting_negative_feedback_or_copying_self_descriptions(self):
        for word in ("换个思路", "列个清单", "主动找我", "温柔", "冷静"):
            self.assertEqual(signals("不要太" + word)[0][1], -3)
        self.assertFalse(signals("我今天很冷静，也没啥事"))
        self.assertFalse(signals("我性格很活泼"))
        self.assertFalse(signals("密码是温柔一点"))
        self.assertFalse(extract_fact("我不想让你记住我叫李芳"))
        self.assertEqual(signals("我今天很累，请温柔一点")[0][1], 3)

    def test_switching_roles_keeps_privacy_choices(self):
        self.app.request("PATCH", BASE + "/adaptation",
                         dict(generation=self.gen, learning=False, call_memory=False))
        profile = self.post("/personas/other/hire", traits_vector=START,
                            preferences={"callName": "测试"})["profile"]
        self.assertFalse(profile["learning"] or profile["call_memory"])
        self.assertNotEqual(profile["generation"], self.gen)

    def test_voice_codec_and_bounds(self):
        with patch("companion.dashboard.transcribe", return_value="请记住，我叫小树。") as asr:
            self.assertTrue(self.event(1, "voice", pcm="test", codec="ima4")["saved"])
            asr.assert_called_once_with("test", "ima4")
        for codec, n in (("bad", 900), ("ima4", 799), ("ima4", 192001)):
            with self.assertRaises(ValueError):
                transcribe(base64.b64encode(bytes(n)).decode(), codec)
