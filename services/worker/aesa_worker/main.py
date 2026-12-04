from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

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
            lease = None
            heartbeat = None
            try:
                # O lease é a segunda barreira: o claim no Postgres já impede dois
                # workers, mas um worker que travou (GC, I/O, máquina congelada)
                # pode sobreviver ao próprio claim. Com fencing, ele é barrado na
                # hora de mutar.
                leases = getattr(orchestrator, "leases", None)
                lease = None if leases is None else await leases.acquire(run_id, settings.worker_id)
                if leases is not None and lease is None:
                    logger.warning("run %s já possui lease ativo; ignorando", run_id)
                    return
                if hasattr(orchestrator, "set_lease"):
                    orchestrator.set_lease(run_id, lease)
                heartbeat = asyncio.create_task(
                    _keep_lease_alive(orchestrator, run_id, lease, settings)
                )
                await orchestrator.start_run(run_id)
            except Exception:  # noqa: BLE001 - one bad run must not stop the worker
                logger.exception("run %s failed inside the worker loop", run_id)
            finally:
                if heartbeat is not None:
                    heartbeat.cancel()
                if lease is not None:
                    if hasattr(orchestrator, "clear_lease"):
                        orchestrator.clear_lease(run_id, lease)
                    await leases.release(lease)
                WORKER_ACTIVE.dec()
                await _observe_queue_wait(settings, db, run_id, started)

    await asyncio.gather(*(execute(run_id) for run_id in run_ids))
    # Gauges globais (sessões/ativos) envelhecem quando sessões são fechadas sem
    # passar pelo fluxo do run; recalcular ao fim do batch mantém o painel honesto.
    await orchestrator.refresh_gauges()
    return len(run_ids)


async def _keep_lease_alive(orchestrator, run_id: str, lease: Any, settings) -> None:
    """Renova o lease enquanto o run roda; sem isso um run longo perde a posse."""
    interval = max(1, settings.lease_heartbeat_seconds)
    while True:
        await asyncio.sleep(interval)
        try:
            if not await orchestrator.leases.heartbeat(lease):
                logger.error("lease perdido para o run %s: parando renovação", run_id)
                return
        except Exception:  # noqa: BLE001 - redis caiu; tenta de novo no próximo ciclo
            logger.warning("falha ao renovar lease do run %s", run_id)


async def recover_stale_runs(settings, db: Database, dispatcher: Any = None) -> int:
    """Requeue runs abandoned by a worker that died mid-execution.

    A run is only "abandoned" when it has been `running` for longer than the
    configured threshold: the worker claims by flipping the status, so a crash
    leaves it `running` forever with nobody holding it.
    """
    threshold = max(60, settings.stale_run_seconds)
    async with db.session() as session:
        result = await session.execute(
            text(
                # queued_at é reescrito: a espera recomeça quando o run volta à fila.
                "UPDATE workflow_runs SET status = 'queued', queued_at = :now "
                "WHERE status = 'running' "
                "AND started_at < :cutoff "
                "RETURNING id"
            ),
            {
                "cutoff": datetime.now(UTC) - timedelta(seconds=threshold),
                "now": datetime.now(UTC),
            },
        )
        recovered = [row[0] for row in result.all()]
        await session.commit()
    if recovered and dispatcher is not None:
        for run_id in recovered:
            with contextlib.suppress(Exception):  # lease órfão expira sozinho
                await dispatcher.leases.force_release(run_id)
    if recovered:
        RECOVERED_RUNS.inc(len(recovered))
        # Contador compartilhado: o /ops da API precisa ver o que o worker recuperou,
        # e o processo do worker não é raspado pela API.
        with contextlib.suppress(Exception):
            await _bump_shared_counter("aesa:stats:recovered_runs", len(recovered))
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


async def _heartbeat(settings) -> None:
    """Marca este processo de worker como vivo por 90 s."""
    if not settings.redis_url:
        return
    with contextlib.suppress(Exception):
        import redis.asyncio as aioredis

        client = aioredis.from_url(settings.redis_url, decode_responses=True)
        try:
            await client.set(
                f"aesa:worker:{settings.worker_id}", str(int(time.time())), ex=90
            )
        finally:
            await client.aclose()


async def _bump_shared_counter(key: str, amount: int) -> None:
    settings = get_settings()
    if not settings.redis_url:
        return
    import redis.asyncio as aioredis

    client = aioredis.from_url(settings.redis_url, decode_responses=True)
    try:
        await client.incrby(key, amount)
    finally:
        await client.aclose()


async def _connect_redis(settings) -> Any:
    """Cliente único do worker: leases, DLQ e orçamento precisam sobreviver ao
    processo, então não podem morar em memória local."""
    if not settings.redis_url:
        return None
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(settings.redis_url, decode_responses=True)
        await client.ping()
        return client
    except Exception as exc:  # noqa: BLE001 - redis é opcional para rodar local
        logger.warning("sem redis; usando primitivos em memória (%s)", exc)
        return None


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
    redis_client = await _connect_redis(settings)
    orchestrator.bind_redis(redis_client)
    try:
        await recover_stale_runs(settings, db, dispatcher=orchestrator)
        last_sweep = time.monotonic()
        while True:
            if time.monotonic() - last_sweep > settings.stale_run_sweep_seconds:
                await recover_stale_runs(settings, db, dispatcher=orchestrator)
                last_sweep = time.monotonic()
            # Heartbeat: a API só enxerga outros processos por chave compartilhada.
            # Sem isso, "workers disponíveis" ficaria sempre zero entre execuções.
            await _heartbeat(settings)
            processed = await consume_once(settings, db, orchestrator)
            if settings.run_dispatch != "queue":
                await asyncio.sleep(15)
            elif processed == 0:
                # Instant wake-up instead of blind polling, still bounded by a
                # timeout so the sweep above always runs.
                await wait_for_work(settings, db)
    finally:
        if redis_client is not None:
            await redis_client.aclose()
        await db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
