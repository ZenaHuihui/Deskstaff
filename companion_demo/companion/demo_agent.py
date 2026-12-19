"""Built-in demo A2A v1.0 Research Agent (local JSON-RPC server side).

It exists so the developer console can demonstrate the full external delegation
path without registering a third-party agent: Agent Card discovery -> Egress
Gate / consent -> SendMessage -> GetTask -> Artifact -> Result Quarantine.
The returned research text is clearly labelled as simulated demo content.
"""
from __future__ import annotations

import json
import threading
import time
import uuid


def build_agent_card(base_url: str) -> dict:
    base = base_url.rstrip("/")
    return {
        "name": "Research Agent（本地演示）",
        "description": "公开资料检索与要点整理智能体；本服务为幕僚 Demo 内置的 A2A v1.0 模拟端点，返回内容为演示数据。",
        "version": "1.0.0",
        "provider": {"organization": "Chief of Staff Demo", "url": base},
        "supportedInterfaces": [
            {"url": f"{base}/demo-a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
        ],
        "capabilities": {"streaming": False, "pushNotifications": False, "extendedAgentCard": False},
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["text/plain", "text/markdown", "application/json"],
        "skills": [
            {
                "id": "public-research",
                "name": "公开资料调研",
                "description": "针对公开信息进行检索、归纳，输出带要点的调研摘要或对比维度建议。",
                "tags": ["research", "公开资料", "调研", "竞品", "对比"],
                "examples": [
                    "调研三款竞品最近公开发布的功能差异",
                    "整理某个主题的公开资料要点",
                ],
                "inputModes": ["text/plain", "application/json"],
                "outputModes": ["text/markdown", "application/json"],
            }
        ],
        "securitySchemes": {},
        "securityRequirements": [],
        "signatures": [],
    }


def _query_from_message(message: dict) -> str:
    parts = message.get("parts") if isinstance(message, dict) else None
    texts = []
    for part in parts or []:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            texts.append(part["text"].strip())
    return "\n".join(t for t in texts if t) or "（空查询）"


def _demo_report(query: str) -> str:
    short = query.replace("\n", " ").strip()
    if len(short) > 120:
        short = short[:119] + "…"
    return (
        "## 公开资料调研结果（演示数据）\n\n"
        f"**调研主题**：{short}\n\n"
        "> 说明：以下内容由幕僚 Demo 内置的本地模拟 Research Agent 生成，用于验证 A2A 委派、"
        "出站闸门、Task 生命周期与结果隔离流程，不代表真实联网检索结果。\n\n"
        "### 可对比维度建议\n\n"
        "| 维度 | 建议观察点 |\n"
        "| --- | --- |\n"
        "| 核心功能 | 近期公开发布中新增或强调的功能点 |\n"
        "| 目标用户 | 官方定位与主要使用场景 |\n"
        "| 定价与套餐 | 公开价格页中的档位与限制 |\n"
        "| 生态与集成 | 开放接口、插件或合作生态 |\n"
        "| 风险与限制 | 公开说明中的地区、配额或合规限制 |\n\n"
        "### 下一步\n\n"
        "请由本地幕僚结合你手头的资料补全每个维度的具体事实，并标注来源。"
    )


class DemoResearchAgent:
    """In-memory, deterministic A2A v1.0 task handler for the demo server."""

    STEP_WORKING_SECONDS = 0.7
    STEP_DONE_SECONDS = 1.9

    def __init__(self):
        self.lock = threading.RLock()
        self.tasks: dict[str, dict] = {}

    def _task_view(self, task: dict, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        elapsed = now - task["created_at"]
        if task["canceled"]:
            state = "TASK_STATE_CANCELED"
        elif task.get("input_required") and not task.get("input_answered"):
            state = "TASK_STATE_INPUT_REQUIRED"
        elif elapsed < self.STEP_WORKING_SECONDS:
            state = "TASK_STATE_SUBMITTED"
        elif elapsed < self.STEP_DONE_SECONDS:
            state = "TASK_STATE_WORKING"
        else:
            state = "TASK_STATE_COMPLETED"
        view: dict = {
            "id": task["id"],
            "contextId": task["context_id"],
            "status": {"state": state},
            "artifacts": [],
        }
        if state == "TASK_STATE_WORKING":
            view["status"]["message"] = {
                "messageId": f"msg-{task['id']}-progress",
                "role": "ROLE_AGENT",
                "parts": [{"text": "正在整理公开资料要点…"}],
            }
        if state == "TASK_STATE_INPUT_REQUIRED":
            question = task.get("question") or "请补充：是否只看国内公开信息？"
            view["status"]["message"] = {
                "messageId": f"msg-{task['id']}-input",
                "role": "ROLE_AGENT",
                "parts": [{"text": question}],
            }
        if state == "TASK_STATE_COMPLETED" and not task.get("canceled"):
            view["artifacts"] = [{
                "artifactId": f"art-{task['id']}",
                "name": "公开资料调研摘要（演示）",
                "parts": [
                    {"text": _demo_report(task["query"])},
                    {"data": {"demo": True, "query": task["query"], "skill": "public-research"}},
                ],
            }]
        if task.get("history"):
            view["history"] = task["history"][-1:]
        return view

    def card(self, base_url: str) -> dict:
        return build_agent_card(base_url)

    def handle_rpc(self, body: dict) -> dict:
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not body.get("method"):
            return {"jsonrpc": "2.0", "id": body.get("id") if isinstance(body, dict) else None,
                    "error": {"code": -32600, "message": "Invalid Request"}}
        method = body["method"]
        params = body.get("params") if isinstance(body.get("params"), dict) else {}
        req_id = body.get("id")
        try:
            if method == "SendMessage":
                return {"jsonrpc": "2.0", "id": req_id, "result": self._send_message(params)}
            if method == "GetTask":
                return {"jsonrpc": "2.0", "id": req_id, "result": self._get_task(params)}
            if method == "CancelTask":
                return {"jsonrpc": "2.0", "id": req_id, "result": self._cancel_task(params)}
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"}}
        except KeyError:
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32001, "message": "TaskNotFoundError"}}
        except ValueError as exc:
            return {"jsonrpc": "2.0", "id": req_id,
                    "error": {"code": -32602, "message": str(exc)}}

    def _send_message(self, params: dict) -> dict:
        message = params.get("message")
        if not isinstance(message, dict):
            raise ValueError("message 必须是对象")
        context_id = str(message.get("contextId") or uuid.uuid4())
        with self.lock:
            task_id = message.get("taskId")
            if task_id and task_id in self.tasks:
                task = self.tasks[task_id]
                if task.get("input_required") and not task.get("input_answered"):
                    task["input_answered"] = True
                    task["history"].append({"role": "ROLE_USER", "parts": message.get("parts") or []})
                    return {"task": self._task_view(task)}
                # Follow-up on a completed task creates a fresh task in the same context.
                task_id = None
            query = _query_from_message(message)
            task_id = str(task_id or uuid.uuid4())
            task = {
                "id": task_id,
                "context_id": context_id,
                "query": query,
                "created_at": time.time(),
                "canceled": False,
                "input_required": "请补充" in query or "INPUT_REQUIRED" in query,
                "input_answered": False,
                "history": [{"role": "ROLE_USER", "parts": message.get("parts") or []}],
            }
            self.tasks[task_id] = task
            return {"task": self._task_view(task)}

    def _get_task(self, params: dict) -> dict:
        task_id = params.get("id") or params.get("taskId")
        if not task_id:
            raise ValueError("缺少 task id")
        with self.lock:
            task = self.tasks.get(str(task_id))
            if not task:
                raise KeyError(task_id)
            return {"task": self._task_view(task)}

    def _cancel_task(self, params: dict) -> dict:
        task_id = params.get("id") or params.get("taskId")
        if not task_id:
            raise ValueError("缺少 task id")
        with self.lock:
            task = self.tasks.get(str(task_id))
            if not task:
                raise KeyError(task_id)
            view = self._task_view(task)
            if view["status"]["state"] == "TASK_STATE_COMPLETED":
                raise ValueError("TaskNotCancelableError: 任务已到达终态")
            task["canceled"] = True
            return {"task": self._task_view(task)}
