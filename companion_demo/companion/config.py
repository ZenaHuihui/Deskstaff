"""Configuration loading and public snapshots for the developer console.

All paths inside configuration files are relative to the project root so the
whole project can be zipped and moved between machines without rewriting it.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "companion.db"

DEFAULT_CONFIG = {
    "server": {
        "host": "127.0.0.1",
        "port": 8765,
        "open_browser": True,
        "cors_origins": [],
    },
    "model": {
        "provider": "mock",
        "display_name": "CPM-o 4.5 · 本地模拟器",
        "realtime": {
            "base_url": "http://127.0.0.1:8000/v1",
            "chat_path": "/chat/completions",
            "model": "MiniCPM-o-4_5",
            "api_key": "local",
            "api_key_env": "MAP_API_KEY",
            "timeout_seconds": 45,
            "temperature": 0.4,
            "max_tokens": 256,
        },
        "offline": {
            "base_url": "http://127.0.0.1:8000/v1",
            "chat_path": "/chat/completions",
            "model": "MiniCPM-o-4_5",
            "api_key": "local",
            "api_key_env": "MAP_API_KEY",
            "timeout_seconds": 60,
            "temperature": 0.1,
            "max_tokens": 900,
        },
        "duplex": {
            "ws_url_template": "wss://api.modelbest.cn/v1/realtime?mode={mode}&model=MiniCPM-o-4.5-Realtime",
            "api_key_env": "MAP_API_KEY",
            "connect_timeout_seconds": 30,
            "max_queue_wait_seconds": 240,
            "send_timeout_seconds": 60,
            "frame_timeout_seconds": 60,
            "audio_max_seconds": 600,
            "video_max_seconds": 300,
            "flush_interval_ms": 120,
            "audio_window_seconds": 1.0,
            "audio_partial_flush_seconds": 1.0,
            "audio_min_interval_ms": 850,
            "video_frames_per_window": 1,
            "auto_reconnect": True,
            "auto_continue": True,
            "reconnect_max_attempts": 3,
            "reconnect_delay_ms": 300,
        },
    },
    "memory": {
        "embedding": {
            "provider": "hash",
            "dimension": 256,
            "base_url": "http://127.0.0.1:8001/v1",
            "embed_path": "/embeddings",
            "model": "BAAI/bge-m3",
            "api_key": "local",
            "api_key_env": "EMBEDDING_API_KEY",
            "timeout_seconds": 20,
            "batch_size": 32,
        },
        "extraction": {
            "provider": "reuse_offline",
            "base_url": "http://127.0.0.1:8002/v1",
            "chat_path": "/chat/completions",
            "model": "Qwen2.5-1.5B-Instruct",
            "api_key": "local",
            "timeout_seconds": 90,
            "temperature": 0.0,
            "max_tokens": 700,
        },
        "retrieval": {
            "top_k": 4,
            "min_score": 0.22,
            "min_cosine": 0.09,
            "recency_half_life_days": 45,
            "weights": {"semantic": 0.72, "importance": 0.18, "recency": 0.10},
            "max_context_chars": 1200,
        },
        "vector_store": {
            "provider": "sqlite_local",
            "similarity": "cosine",
            "dedupe_threshold": 0.94,
        },
        "maintenance": {
            "enabled": True,
            "half_life_days": 90,
            "archive_below": 0.12,
            "archive_min_age_days": 120,
        },
    },
    "agent": {
        "name": "",
        "persona": (
            "克制、清晰、尊重用户注意力的桌面数字伙伴。你尚未设定固定名称，"
            "不要给自己起名，也不要使用任何具体名字自称；需要指代自己时使用“我”或中性的“助手”。"
            "说话简短、具体，不过度打扰。"
        ),
        "cooldown_seconds": 35,
        "min_confidence": 0.55,
        "quiet_mode": False,
        "max_working_turns": 16,
        "max_working_events": 30,
        "retrieve_top_k": 4,
        "mock_initial_delay_ms": 90,
        "mock_chunk_delay_ms": 28,
    },
    "chief": {
        "max_steps": 12,
        "task_deadline_seconds": 180,
        "external_poll_interval_ms": 350,
        "external_timeout_seconds": 45,
        "approval_ttl_seconds": 86400,
        "strict_egress": True,
        "demo_agent_enabled": True,
        "default_persona": "linyan",
        "persona_dir": "data/personas",
        "seed_memories": True,
        "data_dir": "data/chief",
    },
    "storage": {
        "db_path": "data/companion.db",
    },
}

PUBLIC_SECRET_KEYS = {"api_key"}


def load_dotenv(path: str | Path | None = None) -> None:
    """Load KEY=VALUE pairs from ``companion_demo/.env`` without overriding env vars.

    Values are intentionally never logged. Missing file is a no-op.
    """
    env_path = Path(path) if path else (PROJECT_ROOT / ".env")
    if not env_path.is_file():
        return
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        return


def deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def resolve_db_path(config: dict, base_dir: Path | None = None) -> Path:
    raw = Path(config["storage"]["db_path"]).expanduser()
    if raw.is_absolute():
        return raw
    return ((base_dir or PROJECT_ROOT) / raw).resolve()


def load_config(path: str | Path | None = None, overrides: dict | None = None) -> dict:
    load_dotenv()
    config = copy.deepcopy(DEFAULT_CONFIG)
    if path:
        cfg_path = Path(path)
        if not cfg_path.is_absolute():
            cfg_path = (PROJECT_ROOT / cfg_path).resolve()
        with cfg_path.open("r", encoding="utf-8") as fh:
            config = deep_merge(config, json.load(fh))
    if overrides:
        config = deep_merge(config, overrides)
    return config


def embedding_config(config: dict) -> dict:
    """Return effective embedding config, accepting legacy model.embedding."""
    memory = config.get("memory") or {}
    legacy = (config.get("model") or {}).get("embedding")
    if memory.get("embedding"):
        return copy.deepcopy(memory["embedding"])
    if legacy:
        return copy.deepcopy(legacy)
    return copy.deepcopy(DEFAULT_CONFIG["memory"]["embedding"])


def retrieval_config(config: dict) -> dict:
    base = copy.deepcopy(DEFAULT_CONFIG["memory"]["retrieval"])
    custom = copy.deepcopy(((config.get("memory") or {}).get("retrieval") or {}))
    weights = {**base.get("weights", {}), **(custom.pop("weights", None) or {})}
    base.update(custom)
    base["weights"] = weights
    return base


def vector_store_config(config: dict) -> dict:
    base = copy.deepcopy(DEFAULT_CONFIG["memory"]["vector_store"])
    base.update(copy.deepcopy(((config.get("memory") or {}).get("vector_store") or {})))
    return base


def maintenance_config(config: dict) -> dict:
    base = copy.deepcopy(DEFAULT_CONFIG["memory"]["maintenance"])
    base.update(copy.deepcopy(((config.get("memory") or {}).get("maintenance") or {})))
    return base


def extraction_config(config: dict) -> dict:
    base = copy.deepcopy(DEFAULT_CONFIG["memory"]["extraction"])
    base.update(copy.deepcopy(((config.get("memory") or {}).get("extraction") or {})))
    return base


def _scrub(node) -> None:
    if isinstance(node, dict):
        for key in list(node.keys()):
            if key in PUBLIC_SECRET_KEYS:
                node[key] = "***"
            else:
                _scrub(node[key])
    elif isinstance(node, list):
        for item in node:
            _scrub(item)


def public_model_config(config: dict) -> dict:
    model = copy.deepcopy(config["model"])
    _scrub(model)
    provider = str(model.get("provider", "mock")).lower()
    model["provider"] = provider
    model["is_mock"] = provider == "mock"
    return model


def public_memory_config(config: dict) -> dict:
    payload = {
        "embedding": copy.deepcopy(embedding_config(config)),
        "extraction": copy.deepcopy(extraction_config(config)),
        "retrieval": retrieval_config(config),
        "vector_store": vector_store_config(config),
        "maintenance": maintenance_config(config),
    }
    _scrub(payload)
    payload["embedding"]["provider"] = str(payload["embedding"].get("provider", "hash")).lower()
    payload["extraction"]["provider"] = str(payload["extraction"].get("provider", "reuse_offline")).lower()
    return payload
