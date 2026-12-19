"""Tests for the standard persona protocol (chief.persona/v1) and custom personas."""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from tests.chief_helpers import ChiefHarness


def _spec_from(base: dict, **updates) -> dict:
    spec = copy.deepcopy(base)
    spec.update(updates)
    return spec


class PersonaProtocolTests(unittest.TestCase):
    def setUp(self):
        self.h = ChiefHarness()
        self.base_spec = self.h.chief.persona_registry.export_spec("linyan")

    def tearDown(self):
        self.h.close()

    def test_schema_endpoint_and_exported_spec(self):
        code, schema = self.h.request("GET", "/api/chief/personas/schema")
        self.assertEqual(code, 200)
        self.assertEqual(schema["protocol"], "chief.persona/v1")
        self.assertEqual(schema["schema"]["properties"]["schema"]["const"], "chief.persona/v1")
        self.assertIn("profile", schema["schema"]["required"])
        self.assertEqual(schema["example"]["id"], "linyan")
        self.assertTrue(str(schema["custom_dir"]).endswith("personas"))

        code, exported = self.h.request("GET", "/api/chief/personas/linyan")
        self.assertEqual(code, 200)
        spec = exported["spec"]
        self.assertEqual(spec["schema"], "chief.persona/v1")
        self.assertEqual(spec["id"], "linyan")
        self.assertEqual(exported["persona"]["protocol"], "chief.persona/v1")
        self.assertFalse(exported["persona"]["custom"])
        self.assertEqual(exported["persona"]["source"], "builtin")

        code, catalog = self.h.request("GET", "/api/chief/personas")
        self.assertEqual(code, 200)
        self.assertEqual(catalog["protocol"], "chief.persona/v1")
        self.assertEqual(len(catalog["personas"]), 3)
        self.assertTrue(all(p["schema"] if "schema" in p else True for p in catalog["personas"]))

        code, health = self.h.request("GET", "/api/chief/health")
        self.assertEqual(code, 200)
        self.assertEqual(health["version"], "0.3.0")
        self.assertEqual(health["version_label"], "v0.3")
        self.assertEqual(health["persona_protocol"], "chief.persona/v1")

    def test_validate_reports_helpful_errors(self):
        code, res = self.h.request("POST", "/api/chief/personas/validate", {"spec": {}})
        self.assertEqual(code, 200)
        self.assertFalse(res["valid"])
        self.assertGreaterEqual(len(res["errors"]), 3)

        bad = copy.deepcopy(self.base_spec)
        bad["id"] = "Bad ID!"
        bad["schema"] = "wrong"
        bad["profile"]["traits"] = []
        bad["capabilities"]["tools"] = ["local.summarize", "shell.exec"]
        bad["engine"] = {"type": "vector", "persona_vector_id": "v1"}
        bad["unknown_top"] = 1
        code, res = self.h.request("POST", "/api/chief/personas/validate", {"spec": bad})
        self.assertEqual(code, 200)
        self.assertFalse(res["valid"])
        joined = "\n".join(res["errors"])
        self.assertIn("schema", joined)
        self.assertIn("id", joined)
        self.assertIn("profile.traits", joined)
        self.assertIn("shell.exec", joined)
        self.assertIn("vector", joined)
        self.assertIn("unknown_top", joined)

        good = _spec_from(self.base_spec, id="analyst", name="分析员")
        code, res = self.h.request("POST", "/api/chief/personas/validate", good)
        self.assertEqual(code, 200)
        self.assertTrue(res["valid"], res.get("errors"))
        self.assertEqual(res["normalized"]["id"], "analyst")

    def test_create_chat_update_and_delete_custom_persona(self):
        custom = _spec_from(self.base_spec, id="chenxi", name="辰熙",
                            communication={**self.base_spec["communication"], "tone": "冷静、精确"})
        custom["profile"] = {**self.base_spec["profile"], "tagline": "先看数据，再下判断。"}
        custom["presentation"] = {"color": "#7a4bb3"}
        code, created = self.h.request("POST", "/api/chief/personas", {"spec": custom})
        self.assertEqual(code, 201, created)
        self.assertTrue(created["persona"]["custom"])
        self.assertEqual(created["persona"]["name"], "辰熙")
        self.assertEqual(created["persona"]["protocol"], "chief.persona/v1")
        self.assertTrue((Path(self.h.config["chief"]["persona_dir"]) / "chenxi.persona.json").is_file())

        code, catalog = self.h.request("GET", "/api/chief/personas")
        self.assertEqual(len(catalog["personas"]), 4)
        self.assertIn("chenxi", [p["id"] for p in catalog["personas"] if p["custom"]])

        # set active and chat with custom persona
        code, sw = self.h.request("POST", "/api/chief/personas/active", {"persona_id": "chenxi"})
        self.assertEqual(code, 200)
        self.assertEqual(sw["active_persona_id"], "chenxi")
        code, chat = self.h.request("POST", "/api/chief/chat", {"message": "你好"})
        self.assertEqual(code, 200)
        self.assertEqual(chat["persona_id"], "chenxi")
        self.assertIn("辰熙", chat["reply"])

        # trial with custom persona + adopt
        code, trial = self.h.request("POST", "/api/chief/personas/trials", {"persona_id": "chenxi"})
        self.assertEqual(code, 201)
        trial_id = trial["trial"]["id"]
        code, tr = self.h.request("POST", "/api/chief/chat", {"message": "你是谁？", "session_id": trial_id})
        self.assertEqual(code, 200)
        self.assertIn("辰熙", tr["reply"])

        # update via PUT
        updated = copy.deepcopy(custom)
        updated["name"] = "辰熙二号"
        updated["profile"]["tagline"] = "更新后的人设。"
        code, saved = self.h.request("PUT", "/api/chief/personas/chenxi", {"spec": updated})
        self.assertEqual(code, 200, saved)
        self.assertEqual(saved["persona"]["name"], "辰熙二号")
        code, spec = self.h.request("GET", "/api/chief/personas/chenxi")
        self.assertEqual(spec["spec"]["profile"]["tagline"], "更新后的人设。")

        # deleting an active custom persona falls back to default built-in
        code, removed = self.h.request("DELETE", "/api/chief/personas/chenxi", {})
        self.assertEqual(code, 200)
        self.assertTrue(removed["deleted"])
        self.assertEqual(removed["active_persona_id"], "linyan")
        code, missing = self.h.request("GET", "/api/chief/personas/chenxi")
        self.assertEqual(code, 404)
        code, catalog = self.h.request("GET", "/api/chief/personas")
        self.assertEqual(len(catalog["personas"]), 3)

    def test_builtin_ids_are_read_only(self):
        reserved = _spec_from(self.base_spec, id="linyan", name="冒名林砚")
        code, res = self.h.request("POST", "/api/chief/personas", {"spec": reserved})
        self.assertEqual(code, 400)
        self.assertIn("保留", res["error"]["message"])
        code, res = self.h.request("PUT", "/api/chief/personas/linyan", {"spec": reserved})
        self.assertEqual(code, 400)
        code, res = self.h.request("DELETE", "/api/chief/personas/linyan", {})
        self.assertEqual(code, 400)
        self.assertIn("只读", res["error"]["message"])

    def test_drop_in_custom_file_and_invalid_file_reporting(self):
        persona_dir = Path(self.h.config["chief"]["persona_dir"])
        persona_dir.mkdir(parents=True, exist_ok=True)
        manual = _spec_from(self.base_spec, id="writer", name="执笔")
        manual["profile"] = {**self.base_spec["profile"], "tagline": "先写清楚，再谈漂亮。"}
        (persona_dir / "writer.persona.json").write_text(json.dumps(manual, ensure_ascii=False), encoding="utf-8")
        (persona_dir / "broken.persona.json").write_text("{not json", encoding="utf-8")
        code, catalog = self.h.request("GET", "/api/chief/personas")
        self.assertEqual(code, 200)
        ids = [p["id"] for p in catalog["personas"]]
        self.assertIn("writer", ids)
        self.assertEqual(len(catalog["invalid_custom"]), 1)
        self.assertEqual(catalog["invalid_custom"][0]["file"], "broken.persona.json")
        # custom persona can be activated directly
        code, sw = self.h.request("POST", "/api/chief/personas/active", {"persona_id": "writer"})
        self.assertEqual(code, 200)
        code, chat = self.h.request("POST", "/api/chief/chat", {"message": "你好"})
        self.assertEqual(chat["persona_id"], "writer")
        self.assertIn("执笔", chat["reply"])


if __name__ == "__main__":
    unittest.main()
