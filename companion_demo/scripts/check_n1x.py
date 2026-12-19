"""Manual smoke test against real loopback ports, using a temporary Deskstaff database."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.chief_helpers import ChiefHarness


def call(url, body=None):
    payload = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=90) as res:
        if res.headers.get_content_type() == "application/json":
            return json.load(res)
        return res.read().decode().strip()


def check():
    assert call("http://127.0.0.1:8765/health") == "ready", "MiniCPM 正忙，请等通话结束"
    info = call("http://127.0.0.1:8001/health")
    assert info["ready"] and info["dimension"] == 1024 and info["model"] == "Qwen3-Embedding-0.6B"
    vectors = call("http://127.0.0.1:8001/v1/embeddings",
                   {"input": ["小猫", "我习惯在睡前读一章科幻小说。"], "model": info["model"]})
    norms = [math.sqrt(sum(x*x for x in item["embedding"])) for item in vectors["data"]]
    assert len(norms) == 2 and all(abs(v-1) < 1e-5 for v in norms)
    assert all(len(item["embedding"]) == 1024 for item in vectors["data"])
    print("嵌入服务", info, "向量范数", norms, flush=True)
    app = ChiefHarness("chief.n1x.json")
    try:
        base = app.base
        probe = call(base + "/api/chief/system/probe", {})
        assert probe["ok"] and probe["embedding"]["dimension"] == 1024, probe
        for key, content in [("reading", "用户喜欢睡前读科幻小说。"), ("plant", "用户给窗台上的盆栽取名青柚，每周六浇水。")]:
            memory = call(base + "/api/memories", dict(type="semantic", key=key, content=content))
            assert memory["memory"]["id"]
        query = "我窗边那盆植物叫什么名字？"
        match = call(base + "/api/chief/memory/search", {"query": query})
        print("检索", [(m["key"],m["cosine"]) for m in match["hits"]], flush=True)
        assert match["hits"] and match["hits"][0]["key"] == "plant", match
        assert not call(base + "/api/chief/sessions/main")["messages"]
        profile = {"openness":0.80, "conscientiousness":0.85, "extraversion":0.35,
                   "agreeableness":0.95, "emotional_stability":0.90}
        payload = {"message":query, "force_channel":"chat", "personality":profile}
        req = urllib.request.Request(base + "/api/chief/chat/stream", json.dumps(payload).encode(),
                                     {"Content-Type": "application/json"})
        start = time.monotonic()
        parts, first, result = [], None, None
        with urllib.request.urlopen(req, timeout=90) as res:
            assert res.headers.get_content_type() == "text/event-stream"
            for line in res:
                if not line.startswith(b"data: "):
                    continue
                event = json.loads(line[6:])
                if event["event"] == "delta":
                    first = first or time.monotonic()
                    parts.append(event["text"])
                elif event["event"] == "done":
                    result = event
                else:
                    raise RuntimeError(event)
        assert first and result and not result["memory_warning"]
        print("回复", result["reply"], "首段毫秒", round(1000 * (first-start)),
              "完成毫秒", round(1000 * (time.monotonic()-start)), "片段数", len(parts))
        assert "青柚" in result["reply"] and result["reply"] == "".join(parts).strip()
        assert result["memories"][0]["key"] == "plant"
        details = result["inference"]
        assert details["personality"] == profile and details["injection_steps"] > 0, details
        print("注入次数", details["injection_steps"], "模型首字毫秒", details["first_text_ms"])
        assert len(call(base + "/api/chief/sessions/main")["messages"]) == 2
        print("联调通过")
    finally:
        app.close()


if __name__ == "__main__":
    try:
        check()
    except urllib.error.HTTPError as exc:
        with exc:
            details = exc.read(512).decode(errors="replace")
        raise SystemExit(f"HTTP {exc.code} {exc.url} {details}") from exc
