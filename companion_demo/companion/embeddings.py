"""Embedding providers used by the memory module.

Two real provider implementations share one interface:

* ``HashEmbedding`` — zero-download deterministic character/word hashing used as
  the offline baseline so the console and tests run without model weights.
* ``OpenAIEmbedding`` — HTTP client for a local OpenAI-compatible embedding
  service (for example a locally hosted BGE model). It is production wiring and
  is exercised by the test-suite against a local stub server.

No model weights are downloaded by this project.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit

from .config import embedding_config

_ASCII_TOKEN = re.compile(r"[a-z0-9_]+", re.I)
_CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
_SPACE = re.compile(r"\s+")


class EmbeddingBackendError(RuntimeError):
    """Raised when an embedding backend cannot produce vectors."""


def l2_normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    if norm <= 1e-12:
        return list(vector)
    return [v / norm for v in vector]


def _key_env_names(cfg: dict, defaults: tuple[str, ...]) -> list[str]:
    raw = cfg.get("api_key_env") or list(defaults)
    if isinstance(raw, str):
        names = [p.strip() for p in raw.replace(",", " ").split() if p.strip()]
    elif isinstance(raw, (list, tuple)):
        names = [str(p).strip() for p in raw if str(p).strip()]
    else:
        names = list(defaults)
    for name in defaults:
        if name not in names:
            names.append(name)
    return names


def resolve_embedding_api_key(cfg: dict, defaults: tuple[str, ...] = ("EMBEDDING_API_KEY", "SILICONFLOW_API_KEY")) -> tuple[str, str]:
    """Resolve an embedding API key without ever logging or returning it in metadata."""
    explicit = str(cfg.get("api_key") or "").strip()
    if explicit and explicit.lower() not in {"", "local", "none", "null", "placeholder", "your_api_key"}:
        return explicit, "config"
    for name in _key_env_names(cfg, defaults):
        value = os.environ.get(name, "").strip()
        if value:
            return value, name
    return "", "none"


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b))


class HashEmbedding:
    """Character n-gram + word hashing embedding, deterministic across runs."""

    provider = "hash"
    mode = "local_hash_baseline"

    def __init__(self, dimension: int = 256):
        self.dimension = max(32, int(dimension or 256))
        self.model = f"hash-ngram-{self.dimension}"
        self.endpoint = "local://hash-ngram"
        self.batch_size = 64
        self.signature = f"hash:{self.model}"

    @staticmethod
    def _tokens(text: str) -> list[tuple[str, float]]:
        text = _SPACE.sub(" ", str(text or "").lower()).strip()
        tokens: list[tuple[str, float]] = []
        for word in _ASCII_TOKEN.findall(text):
            tokens.append((f"w:{word}", 1.6))
        for run in _CJK_RUN.findall(text):
            for index, char in enumerate(run):
                tokens.append((f"c:{char}", 1.0))
                if index + 1 < len(run):
                    tokens.append((f"b:{run[index:index + 2]}", 1.8))
        return tokens

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for token, weight in self._tokens(text):
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            index = value % self.dimension
            sign = -1.0 if (value >> 8) & 1 else 1.0
            vector[index] += sign * weight
        return l2_normalize(vector)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return self.embed(texts)

    def meta(self) -> dict:
        return {
            "provider": self.provider,
            "mode": self.mode,
            "model": self.model,
            "dimension": self.dimension,
            "signature": self.signature,
            "endpoint": self.endpoint,
            "batch_size": self.batch_size,
        }


class _LegacyOpenAIEmbedding:
    """Calls a local OpenAI-compatible ``/embeddings`` endpoint (kept for reference)."""

    provider = "openai_compatible"
    mode = "local_openai_compatible"

    def __init__(self, config: dict):
        self.base_url = str(config.get("base_url", "")).rstrip("/")
        embed_path = str(config.get("embed_path", "/embeddings"))
        if not embed_path.startswith("/"):
            embed_path = "/" + embed_path
        self.endpoint = self.base_url + embed_path if self.base_url else ""
        self.model = str(config.get("model", "embedding-model"))
        self.api_key = str(config.get("api_key", "local"))
        self.timeout = float(config.get("timeout_seconds", 20))
        self.dimension = int(config.get("dimension", 0) or 0)
        self.batch_size = max(1, int(config.get("batch_size", 32) or 32))
        # Signature intentionally excludes dimension so auto-detected dimensions
        # do not force a reindex on every restart.
        self.signature = f"openai_compatible:{self.model}@{self.endpoint}"

    def _request_batch(self, batch: list[str]) -> list[list[float]]:
        if not self.endpoint:
            raise EmbeddingBackendError("Embedding base_url 未配置")
        payload = json.dumps({"model": self.model, "input": batch}, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint,
            data=payload,
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:300]
            raise EmbeddingBackendError(f"Embedding 服务返回 HTTP {exc.code}: {body}") from exc
        except urllib.error.URLError as exc:
            raise EmbeddingBackendError(f"无法连接 Embedding 服务 {self.endpoint}: {exc.reason}") from exc
        except (TimeoutError, OSError) as exc:
            raise EmbeddingBackendError(f"Embedding 服务请求失败 {self.endpoint}: {exc}") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise EmbeddingBackendError(f"Embedding 服务返回了非 JSON 响应: {exc}") from exc
        if not isinstance(data, dict) or data.get("error"):
            detail = data.get("error") if isinstance(data, dict) else data
            raise EmbeddingBackendError(f"Embedding 服务返回错误: {str(detail)[:300]}")
        items = data.get("data")
        if not isinstance(items, list):
            raise EmbeddingBackendError("Embedding 服务响应缺少 data 数组")
        ordered = sorted(items, key=lambda item: item.get("index", 0) if isinstance(item, dict) else 0)
        vectors: list[list[float]] = []
        for item in ordered:
            try:
                vector = l2_normalize([float(v) for v in item["embedding"]])
            except (KeyError, TypeError, ValueError) as exc:
                raise EmbeddingBackendError("Embedding 响应中存在非法向量") from exc
            vectors.append(vector)
        if len(vectors) != len(batch):
            raise EmbeddingBackendError(f"Embedding 返回条数不匹配：请求 {len(batch)} 条，返回 {len(vectors)} 条")
        return vectors

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        texts = [str(text if text is not None else "") for text in texts]
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start:start + self.batch_size]
            batch_vectors = self._request_batch(batch)
            if batch_vectors:
                dim = len(batch_vectors[0])
                if self.dimension and dim != self.dimension:
                    raise EmbeddingBackendError(
                        f"Embedding 维度不一致：配置为 {self.dimension}，服务返回 {dim}"
                    )
                self.dimension = dim
            vectors.extend(batch_vectors)
        return vectors

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self.embed_batch(texts)

    def meta(self) -> dict:
        return {
            "provider": self.provider,
            "mode": self.mode,
            "model": self.model,
            "dimension": self.dimension,
            "signature": self.signature,
            "endpoint": self.endpoint,
            "batch_size": self.batch_size,
        }


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


class OpenAIEmbedding:
    """OpenAI-compatible ``/embeddings`` provider for both local and remote hosts.

    The same contract covers a remote embedding API (today) and a local
    OpenAI-compatible embedding service (later, e.g. llama.cpp / vLLM / SGLang /
    Ollama / Xinference serving BGE-M3 or Qwen3-Embedding). Switching is purely
    configuration: ``provider``, ``base_url``, ``model`` and ``api_key_env``.
    """

    provider = "openai_compatible"

    def __init__(self, config: dict, mode: str | None = None, key_env_defaults: tuple[str, ...] | None = None):
        self.config = dict(config or {})
        self.base_url = str(self.config.get("base_url", "")).rstrip("/")
        embed_path = str(self.config.get("embed_path", "/embeddings"))
        if not embed_path.startswith("/"):
            embed_path = "/" + embed_path
        self.endpoint = self.base_url + embed_path if self.base_url else ""
        self.model = str(self.config.get("model", "Qwen/Qwen3-Embedding-0.6B"))
        self.timeout = float(self.config.get("timeout_seconds", 20))
        self.dimension = int(self.config.get("dimension", 0) or 0)
        self.batch_size = max(1, int(self.config.get("batch_size", 32) or 32))
        self.max_retries = max(0, min(3, int(self.config.get("max_retries", 1) or 0)))
        self.extra_body = dict(self.config.get("extra_body") or {})
        if self.config.get("dimensions"):
            self.extra_body.setdefault("dimensions", int(self.config["dimensions"]))
        self.key_env_defaults = key_env_defaults or ("EMBEDDING_API_KEY", "SILICONFLOW_API_KEY")
        self.key_env_names = _key_env_names(self.config, self.key_env_defaults)
        host = (urlsplit(self.base_url).hostname or "").lower() if self.base_url else ""
        self.is_local = host in LOCAL_HOSTS
        if mode == "local":
            self.mode = "local_openai_compatible"
        elif mode == "remote":
            self.mode = "remote_openai_compatible"
        else:
            self.mode = "local_openai_compatible" if self.is_local else "remote_openai_compatible"
        self.is_remote = self.mode.startswith("remote")
        # Signature excludes credentials and explicit dimension so auto-detected
        # dimensions do not force a reindex on every restart.
        self.signature = f"{self.mode}:{self.model}@{self.endpoint}"
        self.query_instruction = str(self.config.get("query_instruction") or "").strip()

    def _resolve_key(self) -> tuple[str, str]:
        if self.is_local and not self.is_remote:
            if self.config.get("use_api_key") is False:
                return "", "loopback"
            key, source = resolve_embedding_api_key(self.config, self.key_env_defaults)
            return (key or "local"), (source if key else "local_default")
        return resolve_embedding_api_key(self.config, self.key_env_defaults)

    def api_key_state(self) -> dict:
        key, source = self._resolve_key()
        return {
            "api_key_configured": bool(key),
            "api_key_source": source,
            "api_key_env": self.key_env_names[0],
            "is_remote": self.is_remote,
        }

    def health(self) -> dict:
        state = self.api_key_state()
        return {
            "ok": bool(self.endpoint) and (state["api_key_configured"] or not self.is_remote),
            "provider": self.provider,
            "mode": self.mode,
            "model": self.model,
            "endpoint": self.endpoint,
            "dimension": self.dimension,
            **state,
        }

    def service_ready(self) -> bool:
        """N1X exposes a cheap live check that never embeds user text."""
        if not (self.is_local and not self.is_remote and self.config.get("probe_loopback")):
            return bool(self.health()["ok"])
        url = urljoin(self.base_url, "/health")
        try:
            with urllib.request.urlopen(url, timeout=4) as response:
                status = json.load(response)
            return (isinstance(status, dict) and status.get("ready") is True
                    and status.get("model") == self.model
                    and (not self.dimension or status.get("dimension") == self.dimension))
        except (OSError, ValueError):
            return False

    def _request_batch(self, batch: list[str]) -> list[list[float]]:
        if not self.endpoint:
            raise EmbeddingBackendError("Embedding base_url 未配置")
        key, _source = self._resolve_key()
        if self.is_remote and not key:
            raise EmbeddingBackendError(
                f"未配置远程 Embedding API Key：请设置环境变量 {self.key_env_names[0]}（或 {self.key_env_names[1]}）"
            )
        payload = {"model": self.model, "input": batch, "encoding_format": "float"}
        payload.update(self.extra_body)
        data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            request = urllib.request.Request(self.endpoint, data=data_bytes, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = json.loads(response.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace")[:300]
                last_error = EmbeddingBackendError(f"Embedding 服务返回 HTTP {exc.code}: {body}")
                if exc.code in {408, 429, 500, 502, 503, 504} and attempt < self.max_retries:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                raise last_error from exc
            except urllib.error.URLError as exc:
                last_error = EmbeddingBackendError(f"无法连接 Embedding 服务 {self.endpoint}: {exc.reason}")
                if attempt < self.max_retries:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                raise last_error from exc
            except (TimeoutError, OSError) as exc:
                last_error = EmbeddingBackendError(f"Embedding 服务请求失败 {self.endpoint}: {exc}")
                if attempt < self.max_retries:
                    time.sleep(0.4 * (attempt + 1))
                    continue
                raise last_error from exc
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise EmbeddingBackendError(f"Embedding 服务返回了非 JSON 响应: {exc}") from exc
        else:  # pragma: no cover - loop always breaks or raises
            raise last_error or EmbeddingBackendError("Embedding 请求失败")

        if not isinstance(data, dict) or data.get("error"):
            detail = data.get("error") if isinstance(data, dict) else data
            raise EmbeddingBackendError(f"Embedding 服务返回错误: {str(detail)[:300]}")
        items = data.get("data")
        if not isinstance(items, list):
            raise EmbeddingBackendError("Embedding 服务响应缺少 data 数组")
        ordered = sorted(items, key=lambda item: item.get("index", 0) if isinstance(item, dict) else 0)
        vectors: list[list[float]] = []
        for item in ordered:
            try:
                vector = l2_normalize([float(v) for v in item["embedding"]])
            except (KeyError, TypeError, ValueError) as exc:
                raise EmbeddingBackendError("Embedding 响应中存在非法向量") from exc
            vectors.append(vector)
        if len(vectors) != len(batch):
            raise EmbeddingBackendError(f"Embedding 返回条数不匹配：请求 {len(batch)} 条，返回 {len(vectors)} 条")
        return vectors

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        texts = [str(text if text is not None else "") for text in texts]
        if not texts:
            return []
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start:start + self.batch_size]
            batch_vectors = self._request_batch(batch)
            if batch_vectors:
                dim = len(batch_vectors[0])
                if self.dimension and dim != self.dimension:
                    raise EmbeddingBackendError(
                        f"Embedding 维度不一致：配置为 {self.dimension}，服务返回 {dim}"
                    )
                self.dimension = dim
            vectors.extend(batch_vectors)
        return vectors

    def embed(self, texts: list[str]) -> list[list[float]]:
        return self.embed_batch(texts)

    def meta(self) -> dict:
        state = self.api_key_state()
        return {
            "provider": self.provider,
            "mode": self.mode,
            "model": self.model,
            "dimension": self.dimension,
            "signature": self.signature,
            "endpoint": self.endpoint,
            "batch_size": self.batch_size,
            "is_remote": self.is_remote,
            "api_key_configured": state["api_key_configured"],
            "api_key_source": state["api_key_source"],
            "api_key_env": state["api_key_env"],
        }


REMOTE_PROVIDERS = {"remote_openai", "remote", "remote_openai_compatible", "siliconflow"}
LOCAL_PROVIDERS = {"openai", "openai_compatible", "local", "local_openai", "local_openai_compatible"}


def embedding_provider_catalog() -> list[dict]:
    """Metadata for the developer console: selectable providers and migration path."""
    return [
        {
            "provider": "remote_openai",
            "label": "远程 OpenAI 兼容 Embedding（当前 Demo）",
            "default_base_url": "https://api.siliconflow.cn/v1",
            "recommended_model": "Qwen/Qwen3-Embedding-0.6B",
            "alternatives": ["BAAI/bge-m3"],
            "api_key_env": ["EMBEDDING_API_KEY", "SILICONFLOW_API_KEY"],
            "notes": "1024 维、32K 上下文、支持中文；切换模型或签名会自动重建本地向量索引。",
        },
        {
            "provider": "local_openai",
            "label": "本地 OpenAI 兼容 Embedding（后续本地部署）",
            "default_base_url": "http://127.0.0.1:8001/v1",
            "recommended_model": "Qwen/Qwen3-Embedding-0.6B",
            "alternatives": ["BAAI/bge-m3"],
            "api_key_env": ["EMBEDDING_API_KEY"],
            "notes": "与远程同一 /v1/embeddings 契约；把 base_url 指向本机服务即可，无需改代码。",
        },
    ]


def build_embedding(config: dict):
    """Build the configured embedder from a full config or embedding section."""
    if isinstance(config, dict) and (
        "memory" in config or "embedding" in config
        or ("model" in config and isinstance(config.get("model"), dict))
    ):
        cfg = embedding_config(config)
    else:
        cfg = dict(config or {})
    provider = str(cfg.get("provider", "hash")).lower()
    if provider == "hash":
        return HashEmbedding(int(cfg.get("dimension", 256) or 256))
    if provider in REMOTE_PROVIDERS:
        merged = dict(cfg)
        if provider == "siliconflow":
            merged.setdefault("base_url", "https://api.siliconflow.cn/v1")
            merged.setdefault("model", "Qwen/Qwen3-Embedding-0.6B")
            merged.setdefault("api_key_env", ["EMBEDDING_API_KEY", "SILICONFLOW_API_KEY"])
        return OpenAIEmbedding(merged, mode="remote")
    if provider in LOCAL_PROVIDERS:
        return OpenAIEmbedding(cfg, mode="local" if provider != "openai_compatible" else None)
    raise ValueError(f"不支持的 embedding provider: {provider}")
