"""Packaging and release hygiene tests (portable archive, no absolute paths)."""
from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from companion.config import PROJECT_ROOT


def load_packager():
    script_path = PROJECT_ROOT / "scripts" / "package_release.py"
    spec = importlib.util.spec_from_file_location("package_release", script_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class PackagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_packager()

    def test_absolute_path_detector(self):
        drive_path = "C" + ":" + "\\Users\\demo\\project\\file.txt"
        drive_slash = "D" + ":" + "/work/project/file.txt"
        unc_path = "\\\\" + "fileserver\\share\\folder"
        home_path = "/" + "home/demo/project"
        users_path = "/" + "Users/demo/project"
        file_uri = "file:" + "///tmp/demo.txt"
        for sample in (drive_path, drive_slash, unc_path, home_path, users_path, file_uri):
            self.assertTrue(self.mod.find_absolute_paths(sample), f"should flag: {sample}")
        safe_samples = [
            "http://127.0.0.1:8765/api/memory/search",
            "https://example.invalid/docs",
            "data/companion.db",
            "examples/memory_downstream.py",
            "/api/memory/search",
            "/assets/app.js",
            "local://hash-ngram",
            "config/local.example.json",
        ]
        for sample in safe_samples:
            self.assertEqual(self.mod.find_absolute_paths(sample), [], f"should not flag: {sample}")

    def test_validation_rejects_absolute_paths_and_retired_name(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            (root / "safe.md").write_text("使用相对路径 data/companion.db 与 http://127.0.0.1:8765。", encoding="utf-8")
            self.assertEqual(self.mod.validate_release([root / "safe.md"], root), [])
            (root / "bad_path.md").write_text("配置位置：" + "D" + ":" + "\\project\\config.json", encoding="utf-8")
            problems = self.mod.validate_release([root / "bad_path.md"], root)
            self.assertTrue(any("绝对路径" in item for item in problems), problems)
            (root / "bad_name.md").write_text("旧名字：" + "小\u6816" + "在这里", encoding="utf-8")
            problems = self.mod.validate_release([root / "bad_name.md"], root)
            self.assertTrue(any("固定名字" in item for item in problems), problems)

    def test_release_archive_is_portable_and_excludes_runtime_data(self):
        files = self.mod.collect_release_files(PROJECT_ROOT)
        rels = [path.relative_to(PROJECT_ROOT).as_posix() for path in files]
        self.assertTrue(rels)
        self.assertFalse(any(rel.startswith("data/") or rel == "data" for rel in rels))
        self.assertFalse(any(".venv/" in rel or "__pycache__" in rel or rel.endswith((".pyc", ".db", ".pid", ".log")) for rel in rels))
        for required in ("run_demo.py", "README.md", "docs/PACKAGING_AND_DEPLOYMENT.md",
                         "companion/memory_service.py", "companion/vector_index.py",
                         "examples/memory_downstream.py", "scripts/package_release.py"):
            self.assertIn(required, rels)
        self.assertEqual(self.mod.validate_release(files, PROJECT_ROOT), [])

        output = Path("dist/_packaging_test_release.zip")
        target = (PROJECT_ROOT / output).resolve()
        try:
            result = self.mod.build_archive(output, PROJECT_ROOT)
            self.assertTrue(target.exists())
            self.assertGreater(result["files"], 15)
            self.assertEqual(len(result["sha256"]), 64)
            with zipfile.ZipFile(target, "r") as archive:
                self.assertIsNone(archive.testzip())
                names = archive.namelist()
                self.assertIn("RELEASE_MANIFEST.json", names)
                self.assertIn("run_demo.py", names)
                self.assertIn("docs/PACKAGING_AND_DEPLOYMENT.md", names)
                self.assertIn("examples/memory_downstream.py", names)
                self.assertFalse(any(name.startswith(("data/", "dist/")) for name in names))
                self.assertFalse(any(".venv/" in name or "__pycache__" in name for name in names))
                self.assertTrue(all("\\" not in name and ":" not in name for name in names))
                manifest = json.loads(archive.read("RELEASE_MANIFEST.json").decode("utf-8"))
                self.assertEqual(manifest["name"], "agent-dev-console")
                self.assertEqual(len(manifest["files"]), result["files"] - 1)
                manifest_paths = {item["path"] for item in manifest["files"]}
                self.assertEqual(manifest_paths, {name for name in names if name != "RELEASE_MANIFEST.json"})
        finally:
            if target.exists():
                target.unlink()


if __name__ == "__main__":
    unittest.main()
