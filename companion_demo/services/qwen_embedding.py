"""Offline Qwen3 embedding server. Bind to loopback and forward over SSH."""
from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MODEL = "Qwen3-Embedding-0.6B"
DIMENSION = 1024
MAX_BATCH = 32
MAX_TOKENS = 2048


def parse_request(body):
    if not isinstance(body, dict) or body.get("model") != MODEL:
        raise ValueError(f"model must be {MODEL}")
    items = body.get("input")
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH:
        raise ValueError(f"input must be a string or 1..{MAX_BATCH} strings")
    if not all(isinstance(x, str) and x.strip() for x in items):
        raise ValueError("only nonempty text inputs are supported")
    if body.get("encoding_format", "float") != "float":
        raise ValueError("only float encoding is supported")
    dim = body.get("dimensions", DIMENSION)
    if type(dim) is not int or not 32 <= dim <= DIMENSION:
        raise ValueError("dimensions must be an integer in [32, 1024]")
    return items, dim


class Encoder:
    def __init__(self, path: Path):
        import torch
        from transformers import AutoModel, AutoTokenizer

        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, padding_side="left")
        self.model = AutoModel.from_pretrained(
            path, torch_dtype=torch.bfloat16, attn_implementation="sdpa",
            device_map={"": 0}, low_cpu_mem_usage=True, local_files_only=True,
            use_safetensors=True,
        ).eval()
        if self.model.config.hidden_size != DIMENSION or self.model.config.model_type != "qwen3":
            raise ValueError("unexpected embedding model")
        self.lock = threading.Lock()

    def encode(self, items, dim):
        import torch

        vectors, total = [], 0
        with self.lock, torch.inference_mode():
            for offset in range(0, len(items), 4):
                batch = self.tokenizer(items[offset:offset + 4], padding=True, truncation=True,
                                       max_length=MAX_TOKENS, return_tensors="pt")
                total += int(batch["attention_mask"].sum())
                # With left padding the final position is valid for every sample.
                output = self.model(**batch.to(self.model.device), use_cache=False)
                pooled = output.last_hidden_state[:, -1, :dim].float()
                vectors.extend(torch.nn.functional.normalize(pooled, dim=1).cpu().tolist())
        return vectors, total


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, *args):
        pass  # No request or memory content in access logs.

    def send_json(self, status, result):
        data = json.dumps(result, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def fail(self, status, message):
        self.send_json(status, {"error": {"message": message, "code": status}})

    def do_GET(self):
        if self.path == "/health":
            self.send_json(200, {"ready": True, "model": MODEL, "dimension": DIMENSION,
                                 "device": str(self.server.encoder.model.device), "max_tokens": MAX_TOKENS})
        elif self.path == "/v1/models":
            self.send_json(200, {"object": "list", "data": [{"id": MODEL, "object": "model"}]})
        else:
            self.fail(404, "unknown route")

    def do_POST(self):
        if self.path != "/v1/embeddings":
            return self.fail(404, "unknown route")
        if self.headers.get("Transfer-Encoding") or not self.headers.get("Content-Length", "").isdigit():
            return self.fail(411, "Content-Length required")
        size = int(self.headers["Content-Length"])
        if size > 512 * 1024:
            return self.fail(413, "maximum request size is 512 KiB")
        try:
            items, dim = parse_request(json.loads(self.rfile.read(size)))
        except (ValueError, RecursionError) as exc:
            return self.fail(400, str(exc))
        try:
            vectors, tokens = self.server.encoder.encode(items, dim)
        except Exception as exc:
            print("embedding failed", type(exc).__name__, flush=True)
            return self.fail(503, "embedding inference failed")
        self.send_json(200, {"object": "list", "model": MODEL, "data": [
            {"object": "embedding", "index": i, "embedding": vec} for i, vec in enumerate(vectors)
        ], "usage": {"prompt_tokens": tokens, "total_tokens": tokens}})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model_dir", type=Path)
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    encoder = Encoder(args.model_dir)
    encoder.encode(["启动检查"], DIMENSION)
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
        server.encoder = encoder
        print(f"{MODEL} ready at http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
