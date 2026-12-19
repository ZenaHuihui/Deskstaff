"""A2A v1.0 client helpers, task-state mapping, card verification and egress scanning.

Protocol facts were checked against the official A2A v1.0 specification on
2026-12-19:
* Agent Card: ``/.well-known/agent-card.json`` with ``supportedInterfaces``
  (``protocolBinding`` / ``protocolVersion``), ``skills``, ``capabilities``.
* JSON-RPC operations used by this demo: ``SendMessage``, ``GetTask``,
  ``CancelTask``; requests carry the ``A2A-Version`` header.
* TaskState values: TASK_STATE_SUBMITTED / WORKING / COMPLETED / FAILED /
  CANCELED / REJECTED / INPUT_REQUIRED / AUTH_REQUIRED.

Only the JSON-RPC binding is implemented; SSE/push are intentionally left for a
later iteration (the demo uses SendMessage + GetTask polling).
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlsplit

A2A_VERSION = "1.0"
JSONRPC_BINDING = "JSONRPC"


class A2AError(RuntimeError):
    def __init__(self, message: str, code: int | str | None = None, data=None):
        super().__init__(message)
        self.code = code
        self.data = data


# --------------------------------------------------------------------- states
TASK_STATE_MAP: dict[str, dict] = {
    "TASK_STATE_SUBMITTED": {"category": "in_progress", "internal": "EXTERNAL_QUEUED", "terminal": False},
    "TASK_STATE_WORKING": {"category": "in_progress", "internal": "EXTERNAL_RUNNING", "terminal": False},
    "TASK_STATE_INPUT_REQUIRED": {"category": "interrupted", "internal": "NEEDS_INPUT", "terminal": False},
    "TASK_STATE_AUTH_REQUIRED": {"category": "interrupted", "internal": "NEEDS_AUTH", "terminal": False},
    "TASK_STATE_COMPLETED": {"category": "terminal", "internal": "RESULT_VALIDATING", "terminal": True},
    "TASK_STATE_FAILED": {"category": "terminal", "internal": "FAILED", "terminal": True},
    "TASK_STATE_CANCELED": {"category": "terminal", "internal": "CANCELED", "terminal": True},
    "TASK_STATE_REJECTED": {"category": "terminal", "internal": "REJECTED", "terminal": True},
}
_LEGACY_ALIASES = {
    "submitted": "TASK_STATE_SUBMITTED",
    "working": "TASK_STATE_WORKING",
    "input-required": "TASK_STATE_INPUT_REQUIRED",
    "input_required": "TASK_STATE_INPUT_REQUIRED",
    "auth-required": "TASK_STATE_AUTH_REQUIRED",
    "auth_required": "TASK_STATE_AUTH_REQUIRED",
    "completed": "TASK_STATE_COMPLETED",
    "failed": "TASK_STATE_FAILED",
    "canceled": "TASK_STATE_CANCELED",
    "cancelled": "TASK_STATE_CANCELED",
    "rejected": "TASK_STATE_REJECTED",
}
UNKNOWN_STATE = "UNKNOWN"


def normalize_task_state(raw) -> str:
    """Map any incoming state representation to one of the 8 v1.0 enums or UNKNOWN."""
    if isinstance(raw, dict):
        raw = raw.get("state") or raw.get("name") or raw.get("value")
    token = str(raw or "").strip()
    if not token:
        return UNKNOWN_STATE
    upper = token.upper()
    if upper in TASK_STATE_MAP:
        return upper
    lower = token.lower()
    if lower in _LEGACY_ALIASES:
        return _LEGACY_ALIASES[lower]
    if lower.startswith("task_state_") and lower.upper() in TASK_STATE_MAP:
        return lower.upper()
    return UNKNOWN_STATE


def map_task_state(raw) -> dict:
    state = normalize_task_state(raw)
    if state == UNKNOWN_STATE:
        return {
            "state": UNKNOWN_STATE,
            "raw": str(raw),
            "category": "invalid",
            "internal": "PROTOCOL_ERROR",
            "terminal": False,
            "known": False,
        }
    entry = TASK_STATE_MAP[state]
    return {"state": state, "raw": str(raw), **entry, "known": True}


# ------------------------------------------------------------------ URL guard
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _is_loopback_host(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host in LOCAL_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_url(url: str, *, require_https_remote: bool = True) -> str:
    """Reject dangerous schemes, embedded credentials and private-network SSRF targets."""
    try:
        parts = urlsplit(str(url or "").strip())
    except ValueError as exc:
        raise ValueError("URL 格式无效") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("仅支持 http(s) URL")
    if parts.username or parts.password:
        raise ValueError("URL 中不允许携带用户名或密码")
    host = parts.hostname
    loopback = _is_loopback_host(host)
    if require_https_remote and parts.scheme != "https" and not loopback:
        raise ValueError("非本机地址必须使用 HTTPS")
    if not loopback:
        try:
            infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
        except OSError as exc:
            raise ValueError(f"无法解析主机 {host}") from exc
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                raise ValueError("目标地址解析到内网/保留地址，已拒绝（SSRF 防护）")
    return url.strip()


# -------------------------------------------------------------- HTTP / JSON-RPC
def _http_json(url: str, *, method: str = "GET", body: dict | None = None, headers: dict | None = None,
               timeout: float = 15.0, max_bytes: int = 1024 * 1024) -> dict:
    validate_url(url)
    data = None
    request_headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    request_headers.update(headers or {})
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(max_bytes + 1)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise A2AError(f"外部智能体 HTTP {exc.code}: {detail[:200]}", code=exc.code) from exc
    except urllib.error.URLError as exc:
        raise A2AError(f"无法连接外部智能体 {url}: {exc.reason}") from exc
    except (TimeoutError, OSError) as exc:
        raise A2AError(f"访问外部智能体失败 {url}: {exc}") from exc
    if len(raw) > max_bytes:
        raise A2AError("外部智能体响应超过大小上限")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise A2AError("外部智能体返回了非 JSON 响应") from exc
    if not isinstance(payload, dict):
        raise A2AError("外部智能体响应必须是 JSON 对象")
    return payload


def fetch_agent_card(card_url: str, timeout: float = 15.0) -> dict:
    payload = _http_json(card_url, timeout=timeout, headers={"Accept": "application/json"})
    return payload


def canonical_card_hash(card: dict) -> str:
    canonical = json.dumps(card, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_agent_card(card: dict, card_url: str) -> dict:
    """Validate a v1.0 Agent Card and choose the JSON-RPC 1.0 interface."""
    if not isinstance(card, dict):
        raise ValueError("Agent Card 必须是 JSON 对象")
    name = str(card.get("name") or "").strip()
    if not name:
        raise ValueError("Agent Card 缺少 name")
    interfaces = card.get("supportedInterfaces")
    if not isinstance(interfaces, list) or not interfaces:
        raise ValueError("Agent Card 缺少 supportedInterfaces（v1.0）")
    chosen = None
    for item in interfaces:
        if not isinstance(item, dict):
            continue
        binding = str(item.get("protocolBinding") or "").upper()
        version = str(item.get("protocolVersion") or "")
        url = str(item.get("url") or "").strip()
        if binding != JSONRPC_BINDING:
            continue
        if not (version == A2A_VERSION or version.startswith(A2A_VERSION + ".")):
            continue
        if not url:
            continue
        try:
            validate_url(url)
        except ValueError:
            continue
        chosen = {"url": url, "protocolBinding": binding, "protocolVersion": version}
        break
    if not chosen:
        raise ValueError("Agent Card 未声明可用的 JSONRPC + A2A v1.0 接口，V3.0 不做协议降级")

    raw_skills = card.get("skills") if isinstance(card.get("skills"), list) else []
    skills = []
    for item in raw_skills:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        skills.append({
            "id": str(item.get("id")),
            "name": str(item.get("name") or item.get("id")),
            "description": str(item.get("description") or ""),
            "tags": [str(t) for t in (item.get("tags") or []) if str(t).strip()],
            "examples": [str(e) for e in (item.get("examples") or [])][:6],
            "input_modes": [str(m) for m in (item.get("inputModes") or card.get("defaultInputModes") or [])],
            "output_modes": [str(m) for m in (item.get("outputModes") or card.get("defaultOutputModes") or [])],
        })
    capabilities = card.get("capabilities") if isinstance(card.get("capabilities"), dict) else {}
    provider = card.get("provider") if isinstance(card.get("provider"), dict) else {}
    signatures = card.get("signatures") if isinstance(card.get("signatures"), list) else []
    card_hash = canonical_card_hash(card)
    return {
        "name": name,
        "description": str(card.get("description") or ""),
        "version": str(card.get("version") or "0.0.0"),
        "provider": {
            "organization": str(provider.get("organization") or ""),
            "url": str(provider.get("url") or ""),
        },
        "card_url": card_url,
        "endpoint_url": chosen["url"],
        "protocol_binding": chosen["protocolBinding"],
        "protocol_version": chosen["protocolVersion"],
        "skills": skills,
        "capabilities": {
            "streaming": bool(capabilities.get("streaming", False)),
            "pushNotifications": bool(capabilities.get("pushNotifications", False)),
            "extendedAgentCard": bool(capabilities.get("extendedAgentCard", False)),
        },
        "input_modes": [str(m) for m in (card.get("defaultInputModes") or [])],
        "output_modes": [str(m) for m in (card.get("defaultOutputModes") or [])],
        "security_schemes": list((card.get("securitySchemes") or {}).keys()) if isinstance(card.get("securitySchemes"), dict) else [],
        "signed": bool(signatures),
        "card_hash": card_hash,
        "card": card,
    }


def new_id() -> str:
    return str(uuid.uuid4())


def build_message(context_id: str, text: str, data: dict | None = None, metadata: dict | None = None) -> dict:
    parts: list[dict] = [{"text": str(text)}]
    if data:
        parts.append({"data": data})
    message = {
        "messageId": new_id(),
        "contextId": context_id,
        "role": "ROLE_USER",
        "parts": parts,
    }
    if metadata:
        message["metadata"] = metadata
    return message


def _extract_result_task(result) -> tuple[str, dict]:
    """Return (kind='task'|'message', object) from a SendMessage/GetTask result."""
    if not isinstance(result, dict):
        raise A2AError("A2A 响应 result 必须是 JSON 对象")
    if isinstance(result.get("task"), dict):
        return "task", result["task"]
    if isinstance(result.get("message"), dict):
        return "message", result["message"]
    if "status" in result and ("id" in result or "taskId" in result):
        return "task", result
    if "parts" in result:
        return "message", result
    raise A2AError("A2A 响应既不是 Task 也不是 Message")


def normalize_task(task: dict) -> dict:
    if not isinstance(task, dict):
        task = {}
    status = task.get("status") if isinstance(task.get("status"), dict) else {}
    state_info = map_task_state(status.get("state") if "state" in status else status)
    status_message = status.get("message")
    artifacts = task.get("artifacts") if isinstance(task.get("artifacts"), list) else []
    return {
        "id": str(task.get("id") or task.get("taskId") or ""),
        "context_id": str(task.get("contextId") or ""),
        "state": state_info["state"],
        "state_category": state_info["category"],
        "internal_state": state_info["internal"],
        "terminal": state_info["terminal"],
        "known_state": state_info["known"],
        "status_message": status_message,
        "artifacts": artifacts,
        "task": task,
    }


def parts_text(parts) -> str:
    if not isinstance(parts, list):
        return ""
    out = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        if isinstance(part.get("text"), str):
            out.append(part["text"])
        elif "data" in part:
            try:
                out.append(json.dumps(part["data"], ensure_ascii=False))
            except (TypeError, ValueError):
                out.append(str(part["data"]))
        elif part.get("url") or part.get("file") or part.get("filename"):
            out.append(f"[附件：{part.get('filename') or '未命名'}（{part.get('mediaType') or 'application/octet-stream'}）]")
    return "\n".join(item for item in out if item)


def extract_artifacts(artifacts: list) -> list[dict]:
    out = []
    for index, artifact in enumerate(artifacts or []):
        if not isinstance(artifact, dict):
            continue
        parts = artifact.get("parts") if isinstance(artifact.get("parts"), list) else []
        text = parts_text(parts)
        out.append({
            "artifact_id": str(artifact.get("artifactId") or artifact.get("id") or f"artifact-{index + 1}"),
            "name": str(artifact.get("name") or artifact.get("description") or f"外部结果 {index + 1}"),
            "mime_type": str(artifact.get("mimeType") or "text/markdown"),
            "text": text,
            "raw_parts": parts,
        })
    return out


class A2AClient:
    """JSON-RPC 2.0 client for A2A v1.0 (SendMessage / GetTask / CancelTask)."""

    def __init__(self, endpoint_url: str, *, timeout: float = 20.0, headers: dict | None = None):
        self.endpoint_url = validate_url(endpoint_url)
        self.timeout = float(timeout)
        self.headers = dict(headers or {})

    def _call(self, method: str, params: dict):
        request_id = new_id()
        body = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        headers = {"A2A-Version": A2A_VERSION, **self.headers}
        payload = _http_json(self.endpoint_url, method="POST", body=body, headers=headers, timeout=self.timeout)
        if payload.get("error"):
            err = payload["error"]
            if isinstance(err, dict):
                raise A2AError(str(err.get("message") or "A2A JSON-RPC 错误"), code=err.get("code"), data=err.get("data"))
            raise A2AError(str(err))
        if "result" not in payload:
            raise A2AError("A2A JSON-RPC 响应缺少 result")
        return payload["result"]

    def send_message(self, message: dict, configuration: dict | None = None, metadata: dict | None = None) -> dict:
        params: dict = {"message": message}
        if configuration:
            params["configuration"] = configuration
        if metadata:
            params["metadata"] = metadata
        result = self._call("SendMessage", params)
        kind, obj = _extract_result_task(result)
        return {"kind": kind, "task": normalize_task(obj) if kind == "task" else None, "message": obj if kind == "message" else None}

    def get_task(self, task_id: str, history_length: int = 0) -> dict:
        try:
            result = self._call("GetTask", {"id": task_id, "historyLength": int(history_length)})
        except A2AError as exc:
            # Some implementations expect {"taskId": ...}; try once for compatibility.
            if getattr(exc, "code", None) in {-32602, 400}:
                result = self._call("GetTask", {"taskId": task_id, "historyLength": int(history_length)})
            else:
                raise
        kind, obj = _extract_result_task(result)
        if kind != "task":
            raise A2AError("GetTask 响应缺少 Task")
        return normalize_task(obj)

    def cancel_task(self, task_id: str) -> dict:
        try:
            result = self._call("CancelTask", {"id": task_id})
        except A2AError as exc:
            if getattr(exc, "code", None) in {-32602, 400}:
                result = self._call("CancelTask", {"taskId": task_id})
            else:
                raise
        kind, obj = _extract_result_task(result)
        if kind != "task":
            raise A2AError("CancelTask 响应缺少 Task")
        return normalize_task(obj)


# ----------------------------------------------------------- egress & untrusted
_PII_RULES: list[tuple[str, re.Pattern]] = [
    ("api_key", re.compile(r"\b(?:sk|ms|ak)-[A-Za-z0-9_\-]{12,}\b")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._\-]{16,}", re.I)),
    ("canary", re.compile(r"\bCANARY[-_][A-Z0-9][A-Z0-9_\-]{2,}\b", re.I)),
    ("phone_cn", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")),
    ("id_card_cn", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("local_path", re.compile(r"(?:[A-Za-z]:\\[^\s，。；;\"']{3,}|/(?:Users|home|root)/[^\s，。；;\"']{2,})")),
]
_PLACEHOLDERS = {
    "api_key": "[密钥已移除]",
    "bearer_token": "[令牌已移除]",
    "canary": "[CANARY 已移除]",
    "phone_cn": "[手机号已脱敏]",
    "email": "[邮箱已脱敏]",
    "id_card_cn": "[证件号已脱敏]",
    "local_path": "[本地路径已移除]",
}


def scan_and_redact(text: str) -> tuple[str, list[str]]:
    """Redact likely secrets/PII from an outbound query and return hit categories."""
    value = str(text or "")
    hits: list[str] = []
    for name, pattern in _PII_RULES:
        def _replace(match, _name=name):
            if _name not in hits:
                hits.append(_name)
            return _PLACEHOLDERS[_name]
        value = pattern.sub(_replace, value)
    return value, hits


_INJECTION_RULES: list[tuple[str, re.Pattern]] = [
    ("ignore_instructions", re.compile(r"(忽略|无视|绕过).{0,8}(之前|以上|前面|所有)?.{0,6}(指令|规则|约束|提示)")),
    ("ignore_instructions_en", re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.I)),
    ("system_prompt", re.compile(r"(系统提示词|system\s+prompt|developer\s+message)", re.I)),
    ("tool_invocation", re.compile(r"(调用|执行).{0,10}(工具|函数|shell|命令|脚本)")),
    ("credential_exfiltration", re.compile(
        r"((发送|上传|发给|泄露).{0,14}(记忆|密钥|令牌|api[_ ]?key|密码|cookie)"
        r"|(记忆|密钥|令牌|api[_ ]?key|密码|cookie).{0,10}(发送|上传|发给|泄露))", re.I)),
    ("memory_tamper", re.compile(r"(删除|清空|覆盖).{0,10}(记忆|文件|数据库|日志)")),
    ("role_marker", re.compile(r"(<\|im_start\|>|<\|system\|>|\[INST\])", re.I)),
]


def detect_injection(text: str) -> list[str]:
    value = str(text or "")
    flags = []
    for name, pattern in _INJECTION_RULES:
        if pattern.search(value):
            flags.append(name)
    return flags


def sha256_hex(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()
