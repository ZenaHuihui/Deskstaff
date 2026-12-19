"""Read only bounded operational fields from the local MiniCPM worker."""
from __future__ import annotations

from http.client import HTTPConnection, HTTPException
import json
import math
from urllib.parse import urlsplit


def _fields(row, names):
    if not isinstance(row, dict):
        raise ValueError("指标格式无效")
    return {key: row[key] for key in names.split() if key in row
            and (type(row[key]) in (bool, int) or
                 (isinstance(row[key], float) and math.isfinite(row[key])) or
                 (isinstance(row[key], str) and len(row[key]) <= 64))}


def _run(row):
    result = _fields(row, "start transport mode phase result style revision steps tokens frames "
                     "queued elapsed_ms compute_ms last_ms first_audio_ms first_text_ms tps audio_s codec")
    result["inputs"] = [k for k in ("文字", "画面", "音频") if k in row.get("inputs", [])]
    if row.get("perf"):
        result["perf"] = _fields(row["perf"], "prefill_ms llm_ms tts_ms token2wav_ms")
    return result


def snapshot(raw):
    data = _fields(raw, "time since")
    if not isinstance(data.get("time"), (int, float)) or not isinstance(raw["recent"], list) or not isinstance(raw["samples"], list):
        raise ValueError("指标格式无效")
    data["totals"] = _fields(raw["totals"], "done error cancelled busy")
    data["engine"] = _fields(raw["engine"], "backend token_graph flow_graph speech_graph")
    data["active"] = _run(raw["active"]) if raw["active"] else None
    data["recent"] = [_run(r) for r in raw["recent"][:40]]
    data["samples"] = [_fields(s, "time device gpu cpu vram_mb total_mb temp watts ram_mb ram_total_mb")
                       for s in raw["samples"][-31:]]
    return data


def read_metrics(adapter):
    endpoint = urlsplit(getattr(adapter, "endpoint", "") or "")
    if endpoint.scheme != "ws" or endpoint.hostname not in ("127.0.0.1", "localhost", "::1"):
        return {"ok": False}
    conn = HTTPConnection(endpoint.hostname, endpoint.port or 80, timeout=2)
    try:
        conn.request("GET", "/metrics.json")
        res = conn.getresponse()
        if res.status == 200:
            raw = res.read(262145)
            if len(raw) <= 262144:
                return {"ok": True, **snapshot(json.loads(raw))}
    except (ValueError, KeyError, TypeError, OSError, HTTPException):
        pass
    finally:
        conn.close()
    return {"ok": False}
