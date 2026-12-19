#!/usr/bin/env python3
"""Build a portable source release archive for the developer console.

Usage (from the project root):

    python scripts/package_release.py
    python scripts/package_release.py --output dist/agent-console-portable.zip
    python scripts/package_release.py --check-only

The archive contains only source, static assets, examples, tests, docs and
configs. Runtime data (``data/``), virtual environments, caches, logs and
previously built archives are intentionally excluded. The script also rejects
release files containing absolute filesystem paths or the retired placeholder
name.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path, PurePosixPath

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VERSION = "1.1.0"
DEFAULT_OUTPUT = "dist/agent-dev-console-portable.zip"
INCLUDE = [
    "run_demo.py", "run_chief.py", "services", "README.md", "docs", "config", "personas", "companion", "web",
    "examples", "tests", "scripts", ".gitignore", "pyproject.toml", "requirements.lock.txt",
]
EXCLUDE_DIRS = {"__pycache__", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".idea", ".vscode"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".pyd", ".db", ".db-shm", ".db-wal", ".pid", ".log", ".zip"}
TEXT_SUFFIXES = {".md", ".json", ".py", ".js", ".css", ".html", ".txt", ".toml", ".yml", ".yaml", ""}
LEGACY_PLACEHOLDER = "小\u6816"
ABSOLUTE_PATH_PATTERNS = {
    "windows_drive": re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]"),
    "unc_share": re.compile(r"(?<!\\)\\\\[A-Za-z0-9._-]+\\[A-Za-z0-9._$-]{2,}"),
    "posix_home_or_system": re.compile(r"(?<![\w:])/(?:home|Users|root|opt|mnt|srv|var/www|etc)/"),
    "file_uri": re.compile(r"file:" + r"///", re.I),
}


def find_absolute_paths(text: str) -> list[str]:
    findings: list[str] = []
    for name, pattern in ABSOLUTE_PATH_PATTERNS.items():
        for match in pattern.finditer(text):
            findings.append(f"{name}:{match.group(0)}")
    return findings


def collect_release_files(root: Path = PROJECT_ROOT) -> list[Path]:
    files: list[Path] = []
    for item in INCLUDE:
        path = root / item
        if not path.exists():
            continue
        if path.is_file():
            files.append(path)
            continue
        for child in sorted(path.rglob("*")):
            if not child.is_file():
                continue
            rel_parts = child.relative_to(root).parts
            if any(part in EXCLUDE_DIRS for part in rel_parts):
                continue
            if child.name == ".DS_Store" or child.suffix.lower() in EXCLUDE_SUFFIXES:
                continue
            if "__pycache__" in rel_parts:
                continue
            files.append(child)
    return sorted(set(files), key=lambda p: p.relative_to(root).as_posix())


def validate_release(files: list[Path], root: Path = PROJECT_ROOT) -> list[str]:
    problems: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        if path.suffix.lower() not in TEXT_SUFFIXES and path.name != ".gitignore":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            problems.append(f"{rel}: 不是 UTF-8 文本")
            continue
        if LEGACY_PLACEHOLDER in text:
            problems.append(f"{rel}: 包含已停用的固定名字")
        for finding in find_absolute_paths(text):
            problems.append(f"{rel}: 包含绝对路径片段 {finding}")
    return problems


def build_archive(output: Path, root: Path = PROJECT_ROOT, check_only: bool = False) -> dict:
    files = collect_release_files(root)
    problems = validate_release(files, root)
    if problems:
        raise RuntimeError("发布校验失败：\n" + "\n".join("- " + item for item in problems))

    manifest = {
        "name": "agent-dev-console",
        "version": VERSION,
        "description": "智能体开发控制台（可观察 Demo）便携源码包",
        "files": [
            {"path": path.relative_to(root).as_posix(),
             "bytes": path.stat().st_size,
             "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in files
        ],
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    if check_only:
        return {"output": None, "files": len(files), "manifest_bytes": len(manifest_bytes),
                "problems": problems, "dry_run": True}

    output = output.resolve()
    try:
        output.relative_to(root.resolve())
    except ValueError as exc:
        raise RuntimeError("输出路径必须位于项目目录内（使用相对路径）") from exc
    if output.suffix.lower() != ".zip":
        raise RuntimeError("输出文件必须以 .zip 结尾")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            archive.write(path, path.relative_to(root).as_posix())
        archive.writestr("RELEASE_MANIFEST.json", manifest_bytes)
    with zipfile.ZipFile(output, "r") as archive:
        bad = archive.testzip()
        if bad is not None:
            raise RuntimeError(f"压缩包完整性校验失败：{bad}")
        names = archive.namelist()
        for name in names:
            pure = PurePosixPath(name)
            if pure.is_absolute() or ".." in pure.parts or ":" in name or "\\" in name:
                raise RuntimeError(f"压缩包包含非法成员路径：{name}")
            if name.startswith(("data/", "dist/")) or "/__pycache__/" in f"/{name}/":
                raise RuntimeError(f"压缩包包含不应发布的运行文件：{name}")
        archive_bytes = output.read_bytes()
    return {
        "output": output.relative_to(root.resolve()).as_posix(),
        "files": len(files) + 1,
        "bytes": len(archive_bytes),
        "sha256": hashlib.sha256(archive_bytes).hexdigest(),
        "problems": [],
        "dry_run": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="构建智能体开发控制台便携源码包")
    parser.add_argument("--output", default=DEFAULT_OUTPUT,
                        help="压缩包输出路径（相对项目目录，默认 dist/agent-dev-console-portable.zip）")
    parser.add_argument("--check-only", action="store_true", help="只校验发布文件，不写压缩包")
    args = parser.parse_args()
    output = Path(args.output)
    if output.is_absolute():
        print("输出路径必须使用相对项目目录的相对路径。", file=sys.stderr)
        return 2
    try:
        result = build_archive(output, check_only=args.check_only)
    except Exception as exc:  # noqa: BLE001
        print(f"打包失败：{exc}", file=sys.stderr)
        return 1
    if result["dry_run"]:
        print(f"校验通过：{result['files']} 个发布文件，无绝对路径或停用名称。")
    else:
        print("打包完成：")
        print(f"  压缩包 : {result['output']}")
        print(f"  文件数 : {result['files']}")
        print(f"  大小   : {result['bytes']} bytes")
        print(f"  SHA256 : {result['sha256']}")
        print("  已校验：ZIP 完整性、成员路径、无绝对路径、无停用固定名称、无运行时数据/缓存。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
