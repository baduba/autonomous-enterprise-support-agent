from __future__ import annotations

import asyncio
import logging

from fastapi import FastAPI

logger = logging.getLogger("aesa.api.tasks")


def spawn(app: FastAPI, coro) -> asyncio.Task:
    """Run a coroutine in the background and surface failures in the logs."""
    task = asyncio.create_task(coro)
    app.state.background_tasks.add(task)

    def _done(completed: asyncio.Task) -> None:
        app.state.background_tasks.discard(completed)
        if completed.cancelled():
            return
        exc = completed.exception()
        if exc is not None:
            logger.error("background task failed: %s: %s", type(exc).__name__, exc, exc_info=exc)

    task.add_done_callback(_done)
    return task
