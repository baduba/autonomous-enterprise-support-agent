from __future__ import annotations

import asyncio
import logging

from aesa_agent.orchestrator import AgentOrchestrator
from aesa_agent.providers.router import LLMRouter
from aesa_core.config import get_settings
from aesa_core.db import Database
from aesa_core.events import build_event_bus
from aesa_core.models import WorkflowRun
from aesa_core.search import build_search_index
from aesa_core.telemetry import WORKER_ACTIVE
from sqlalchemy import select, update

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("aesa.worker")


async def consume_once(settings, db: Database, orchestrator: AgentOrchestrator) -> int:
    """Claim queued runs atomically.

    The UPDATE ... RETURNING claim makes it impossible for two workers (or the API in
    inline mode) to execute the same run: only the process that observed
    ``status='queued'`` and flipped it to ``running`` gets the row back.
    """
    async with db.session() as session:
        result = await session.execute(
            update(WorkflowRun)
            .where(
                WorkflowRun.id.in_(
                    select(WorkflowRun.id)
                    .where(WorkflowRun.status == "queued")
                    .order_by(WorkflowRun.started_at)
                    .limit(10)
                    .scalar_subquery()
                )
            )
            .values(status="running")
            .returning(WorkflowRun.id)
        )
        run_ids = [row[0] for row in result.all()]
        await session.commit()
    if not run_ids:
        return 0

    # Runs are independent, so execute them concurrently up to the configured cap.
    # The claim above already guarantees no other worker holds these rows.
    semaphore = asyncio.Semaphore(max(1, settings.worker_concurrency))

    async def execute(run_id: str) -> None:
        async with semaphore:
            WORKER_ACTIVE.inc()
            try:
                await orchestrator.start_run(run_id)
            except Exception:  # noqa: BLE001 - one bad run must not stop the worker
                logger.exception("run %s failed inside the worker loop", run_id)
            finally:
                WORKER_ACTIVE.dec()

    await asyncio.gather(*(execute(run_id) for run_id in run_ids))
    return len(run_ids)


async def main() -> None:
    settings = get_settings()
    if settings.run_dispatch != "queue":
        logger.warning(
            "AESA_RUN_DISPATCH=%s; worker will idle. Set it to 'queue' to process runs here.",
            settings.run_dispatch,
        )
    db = Database(settings.database_url)
    await db.create_all()
    orchestrator = AgentOrchestrator(
        settings=settings,
        db=db,
        event_bus=build_event_bus(settings.redis_url),
        search_index=build_search_index(settings.search_backend, settings.embedding_dim),
        router=LLMRouter(settings),
    )
    try:
        while True:
            processed = await consume_once(settings, db, orchestrator)
            if settings.run_dispatch != "queue":
                await asyncio.sleep(15)
            elif processed == 0:
                await asyncio.sleep(0.5)
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
