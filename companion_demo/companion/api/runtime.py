"""Small shared helpers for API routers."""
from __future__ import annotations

from starlette.concurrency import run_in_threadpool


async def call(fn, *args, **kwargs):
    """Run a blocking service function in Starlette's worker threadpool."""
    return await run_in_threadpool(fn, *args, **kwargs)
