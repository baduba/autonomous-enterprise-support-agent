from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta

from aesa_agent.orchestrator import AgentOrchestrator
from aesa_agent.providers.router import LLMRouter
from aesa_core.config import get_settings
from aesa_core.db import Database
from aesa_core.events import build_event_bus
from aesa_core.models import WorkflowRun
from aesa_core.search import build_search_index
from aesa_core.telemetry import QUEUE_WAIT, RECOVERED_RUNS, WORKER_ACTIVE
from aesa_core.timeutil import ensure_utc
from sqlalchemy import select, text, update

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
            started = time.perf_counter()
            try:
                await orchestrator.start_run(run_id)
            except Exception:  # noqa: BLE001 - one bad run must not stop the worker
                logger.exception("run %s failed inside the worker loop", run_id)
            finally:
                WORKER_ACTIVE.dec()
                await _observe_queue_wait(settings, db, run_id, started)

    await asyncio.gather(*(execute(run_id) for run_id in run_ids))
    # Gauges globais (sessões/ativos) envelhecem quando sessões são fechadas sem
    # passar pelo fluxo do run; recalcular ao fim do batch mantém o painel honesto.
    await orchestrator.refresh_gauges()
    return len(run_ids)


async def recover_stale_runs(settings, db: Database) -> int:
    """Requeue runs abandoned by a worker that died mid-execution.

    A run is only "abandoned" when it has been `running` for longer than the
    configured threshold: the worker claims by flipping the status, so a crash
    leaves it `running` forever with nobody holding it.
    """
    threshold = max(60, settings.stale_run_seconds)
    async with db.session() as session:
        result = await session.execute(
            text(
                "UPDATE workflow_runs SET status = 'queued' "
                "WHERE status = 'running' "
                "AND started_at < :cutoff "
                "RETURNING id"
            ),
            {"cutoff": datetime.now(UTC) - timedelta(seconds=threshold)},
        )
        recovered = [row[0] for row in result.all()]
        await session.commit()
    if recovered:
        RECOVERED_RUNS.inc(len(recovered))
        logger.warning("requeued %d abandoned run(s): %s", len(recovered), ", ".join(recovered[:5]))
    return len(recovered)


async def _observe_queue_wait(settings, db: Database, run_id: str, started: float) -> None:
    """Espera em fila = tempo entre o enfileiramento e o início do processamento."""
    try:
        async with db.session() as session:
            row = (
                await session.execute(
                    select(WorkflowRun.started_at).where(WorkflowRun.id == run_id)
                )
            ).scalar_one_or_none()
        if row is not None:
            waited = (datetime.now(UTC) - ensure_utc(row)).total_seconds()
            if waited >= 0:
                QUEUE_WAIT.observe(min(waited, 300))
    except Exception:  # noqa: BLE001 - métrica nunca derruba o worker
        return


async def wait_for_work(settings, db: Database) -> int:
    """Block until a wake signal arrives or the poll interval elapses."""
    redis_url = settings.redis_url
    if not redis_url:
        await asyncio.sleep(0.5)
        return 0
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(redis_url, decode_responses=True)
        try:
            await client.blpop(["aesa:runs"], timeout=1)
        finally:
            await client.aclose()
    except Exception:  # noqa: BLE001 - redis is optional; polling still works
        await asyncio.sleep(0.5)
    return 0


def _start_metrics_server(settings) -> None:
    """O worker é outro processo: sem endpoint próprio, as métricas dele (LLM,
    ferramentas, fila) nunca chegam ao Prometheus, que só raspa a API."""
    if not settings.metrics_enabled:
        return
    try:
        from prometheus_client import start_http_server

        start_http_server(settings.worker_metrics_port)
        logger.info("worker metrics on :%s", settings.worker_metrics_port)
    except Exception as exc:  # noqa: BLE001 - métrica nunca impede o trabalho
        logger.warning("worker metrics disabled (%s)", exc)


async def main() -> None:
    settings = get_settings()
    _start_metrics_server(settings)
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
        await recover_stale_runs(settings, db)
        last_sweep = time.monotonic()
        while True:
            if time.monotonic() - last_sweep > settings.stale_run_sweep_seconds:
                await recover_stale_runs(settings, db)
                last_sweep = time.monotonic()
            processed = await consume_once(settings, db, orchestrator)
            if settings.run_dispatch != "queue":
                await asyncio.sleep(15)
            elif processed == 0:
                # Instant wake-up instead of blind polling, still bounded by a
                # timeout so the sweep above always runs.
                await wait_for_work(settings, db)
    finally:
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
