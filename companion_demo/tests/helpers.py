"""Shared test helpers."""
from __future__ import annotations

import copy
from pathlib import Path

from companion.config import DEFAULT_CONFIG, PROJECT_ROOT, deep_merge, load_config

FAST_AGENT = {
    "mock_initial_delay_ms": 0,
    "mock_chunk_delay_ms": 0,
}


def make_config(db_path, overrides: dict | None = None) -> dict:
    config = load_config(PROJECT_ROOT / "config" / "demo.json")
    config = deep_merge(config, {"agent": FAST_AGENT})
    if overrides:
        config = deep_merge(config, overrides)
    config["storage"]["db_path"] = str(db_path)
    return config


def minimal_config(overrides: dict | None = None) -> dict:
    config = copy.deepcopy(DEFAULT_CONFIG)
    config["agent"].update(FAST_AGENT)
    if overrides:
        config = deep_merge(config, overrides)
    return config
