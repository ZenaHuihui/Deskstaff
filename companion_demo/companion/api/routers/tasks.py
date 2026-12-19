"""Tasks, approvals, external jobs and artifacts."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..common import read_json
from ..deps import get_chief
from ..runtime import call

router = APIRouter(prefix="/api/chief", tags=["tasks"])


@router.get("/tasks")
async def list_tasks(chief=Depends(get_chief)):
    return {"tasks": await call(chief.list_tasks, 60)}


@router.get("/tasks/{task_id}")
async def get_task(task_id: str, chief=Depends(get_chief)):
    return {"task": await call(chief.get_task, task_id)}


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str, request: Request, chief=Depends(get_chief)):
    await read_json(request)
    return {"task": await call(chief.cancel_task, task_id)}


@router.get("/approvals")
async def list_approvals(request: Request, chief=Depends(get_chief)):
    state = request.query_params.get("state")
    if state in {"", "all"}:
        state = None
    return {"approvals": await call(chief.list_approvals, state)}


@router.post("/approvals/{approval_id}/approve")
async def approve(approval_id: str, request: Request, chief=Depends(get_chief)):
    await read_json(request)
    return {"task": await call(chief.approve_approval, approval_id)}


@router.post("/approvals/{approval_id}/reject")
async def reject(approval_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return {"task": await call(chief.reject_approval, approval_id, str(data.get("reason") or ""))}


@router.get("/jobs")
async def list_jobs(chief=Depends(get_chief)):
    return {"jobs": await call(chief.list_jobs, 60)}


@router.post("/jobs/{job_id}/respond")
async def respond_job(job_id: str, request: Request, chief=Depends(get_chief)):
    data = await read_json(request)
    return {"job": await call(chief.respond_job, job_id, str(data.get("answer") or ""))}


@router.get("/artifacts")
async def list_artifacts(request: Request, chief=Depends(get_chief)):
    task_id = request.query_params.get("task_id") or None
    return {"artifacts": await call(chief.list_artifacts, task_id=task_id, limit=60)}


@router.get("/artifacts/{artifact_id}")
async def get_artifact(artifact_id: str, chief=Depends(get_chief)):
    return {"artifact": await call(chief.get_artifact, artifact_id)}
