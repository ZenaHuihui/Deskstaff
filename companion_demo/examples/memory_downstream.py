#!/usr/bin/env python3
"""Minimal downstream example for the memory module.

Run the developer console first, then call this script from the project root:

    python examples/memory_downstream.py --query "把昨天没收尾的方案接着做完"

It shows the smallest useful integration pattern:
    GET  /api/memory/status   -> inspect which embedding/extraction backends are active
    POST /api/memory/search   -> retrieve hits + a prompt-ready context block
Only the Python standard library is required.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request


def call_json(server: str, method: str, path: str, body: dict | None = None, timeout: float = 30.0) -> dict:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(server.rstrip("/") + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"{method} {path} 返回 HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接开发控制台 {server}: {exc.reason}") from exc
    return json.loads(payload) if payload else {}


def search_memory(server: str, query: str, top_k: int = 3) -> dict:
    """The only downstream call needed to retrieve memory + prompt context."""
    return call_json(server, "POST", "/api/memory/search", {"query": query, "top_k": top_k})


def main() -> int:
    parser = argparse.ArgumentParser(description="记忆模块最小下游示例")
    parser.add_argument("--server", default="http://127.0.0.1:8765", help="开发控制台地址")
    parser.add_argument("--query", default="把昨天没收尾的方案接着做完", help="要检索的问题")
    parser.add_argument("--top-k", type=int, default=3, help="最多返回几条记忆（1–50）")
    parser.add_argument("--json", action="store_true", help="只输出完整 JSON，便于脚本继续处理")
    args = parser.parse_args()

    try:
        status = call_json(args.server, "GET", "/api/memory/status")
        result = search_memory(args.server, args.query, top_k=args.top_k)
    except Exception as exc:  # noqa: BLE001
        print(f"下游示例调用失败：{exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"status": status, "search": result}, ensure_ascii=False, indent=2))
        return 0

    emb = status.get("embedding", {})
    vec = status.get("vector_store", {})
    ext = status.get("extraction", {})
    print("=== 记忆后端 ===")
    print(f"Embedding : {emb.get('provider')} / {emb.get('model')} / {emb.get('dimension')} 维")
    print(f"空间签名  : {emb.get('signature')}")
    print(f"向量索引  : {vec.get('indexed_vectors', 0)}/{vec.get('active_memories', 0)} 条活跃记忆已索引，签名一致={vec.get('space_ready')}")
    print(f"提取通道  : {ext.get('provider')} / {ext.get('model')} / {ext.get('mode')}")
    for warning in status.get("warnings", []):
        print(f"提示      : {warning}")

    print("\n=== 检索结果 ===")
    print(f"query: {result.get('query')}  ·  hits: {result.get('count')}  ·  latency: {result.get('latency_ms')} ms")
    hits = result.get("hits", [])
    if not hits:
        print("（没有命中达到阈值的记忆）")
    for index, hit in enumerate(hits, start=1):
        print(f"{index}. [{hit.get('type_label') or hit.get('type')}] {hit.get('key')}  "
              f"score={hit.get('score')}  cosine={hit.get('cosine')}")
        print(f"   {hit.get('content')}")

    print("\n=== 下游可直接注入的提示词上下文 ===")
    print(result.get("context", ""))
    print("\n=== 下游接入只需这一段 ===")
    print('result = search_memory(server, query, top_k=3)')
    print('prompt = result["context"] + "\\n\\n用户问题：" + query')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
