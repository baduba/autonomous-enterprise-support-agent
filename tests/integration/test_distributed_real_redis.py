"""Coordenação distribuída com Redis real (não mock).

Os testes unitários de `tests/unit/test_distributed_limits.py` provam a lógica
dentro de um processo. Aqui o objetivo é outro: provar que **duas instâncias
independentes** (duas réplicas de API, dois workers) enxergam o mesmo estado e
que o estado sobrevive à morte do processo que o criou.

Rodar com a infraestrutura isolada do AESA:

    AESA_TEST_REDIS_URL=redis://127.0.0.1:26379/0 \
    AESA_TEST_POSTGRES_URL=postgresql+asyncpg://aesa:aesa_local_only@127.0.0.1:25432/aesa \
      python -m pytest tests/integration/test_distributed_real_redis.py -q

Sem as variáveis o arquivo inteiro é ignorado (é o caso do CI, que não tem
Redis/Postgres de serviço).
"""

from __future__ import annotations

import asyncio
import os
import uuid

import pytest

REDIS_URL = os.environ.get("AESA_TEST_REDIS_URL")
PG_URL = os.environ.get("AESA_TEST_POSTGRES_URL")

pytestmark = pytest.mark.skipif(
    not REDIS_URL, reason="defina AESA_TEST_REDIS_URL para rodar contra Redis real"
)


@pytest.fixture
async def client_factory():
    import redis.asyncio as aioredis

    created = []

    def make():
        client = aioredis.from_url(REDIS_URL, decode_responses=True)
        created.append(client)
        return client

    yield make
    for client in created:
        await client.aclose()


@pytest.fixture
async def namespace(client_factory):
    """Prefixo único por teste: nunca colide com dados de execução real."""
    client = client_factory()
    prefix = f"test:{uuid.uuid4().hex[:12]}"
    yield prefix
    async for key in client.scan_iter(match=f"*{prefix}*"):
        await client.delete(key)


def _ids(prefix: str) -> tuple[str, str]:
    return f"tenant-{prefix}", f"user-{prefix}"


async def test_budget_reservation_is_atomic_across_two_replicas(client_factory, namespace):
    """Duas réplicas (dois ledgers, dois clientes) não podem furar o mesmo teto.

    10 reservas de 0,1 contra um teto de 0,5, disparadas em paralelo por duas
    instâncias: exatamente 5 passam.
    """
    from aesa_core.distributed import BudgetLimits, RedisBudgetLedger

    tenant, user = _ids(namespace)
    limits = BudgetLimits(user_day_usd=0.5, user_month_usd=100.0)
    replica_a = RedisBudgetLedger(client_factory())
    replica_b = RedisBudgetLedger(client_factory())

    async def attempt(replica):
        return await replica.reserve(tenant_id=tenant, user_id=user, amount_usd=0.1, limits=limits)

    tasks = [attempt(replica_a if index % 2 else replica_b) for index in range(10)]
    reservations = [item for item in await asyncio.gather(*tasks) if item is not None]

    assert len(reservations) == 5
    usage = await replica_a.usage(tenant_id=tenant, user_id=user)
    assert usage.reserved_usd == pytest.approx(0.5, abs=1e-6)


async def test_budget_survives_a_new_replica(client_factory, namespace):
    """Reiniciar o serviço não pode zerar o orçamento consumido."""
    from aesa_core.distributed import BudgetLimits, RedisBudgetLedger

    tenant, user = _ids(namespace)
    limits = BudgetLimits(user_month_usd=1.0)
    first = RedisBudgetLedger(client_factory())
    reservation = await first.reserve(
        tenant_id=tenant, user_id=user, amount_usd=0.25, limits=limits
    )
    await first.settle(reservation, actual_usd=0.25)

    restarted = RedisBudgetLedger(client_factory())
    usage = await restarted.usage(tenant_id=tenant, user_id=user)
    assert usage.spent_usd == pytest.approx(0.25, abs=1e-6)
    assert usage.reserved_usd == pytest.approx(0.0, abs=1e-6)


async def test_bucket_counters_outlive_the_reservation_ttl(client_factory, namespace):
    """O TTL do contador é o do bucket (mês/dia), não o da reserva.

    Amarrar os dois zerava o orçamento mensal horas depois do primeiro uso.
    """
    from aesa_core.distributed import BudgetLimits, RedisBudgetLedger

    tenant, user = _ids(namespace)
    ledger = RedisBudgetLedger(client_factory())
    await ledger.reserve(
        tenant_id=tenant,
        user_id=user,
        amount_usd=0.1,
        limits=BudgetLimits(user_month_usd=10.0),
        ttl_seconds=1,
    )
    client = client_factory()
    keys = await client.keys(f"*aesa:budget:user:{tenant}:{user}:reserved")
    assert keys, "contador mensal precisa existir"
    assert await client.ttl(keys[0]) > 60 * 60 * 24, "TTL do bucket tem de ser de dias"


async def test_abandoned_reservation_is_swept_by_another_replica(client_factory, namespace):
    """Worker morre com reserva aberta: outra réplica recupera o valor."""
    from aesa_core.distributed import BudgetLimits, RedisBudgetLedger

    tenant, user = _ids(namespace)
    limits = BudgetLimits(user_day_usd=1.0, user_month_usd=10.0)
    dying_worker = RedisBudgetLedger(client_factory())
    reservation = await dying_worker.reserve(
        tenant_id=tenant, user_id=user, amount_usd=0.6, limits=limits, ttl_seconds=0
    )
    assert reservation is not None

    survivor = RedisBudgetLedger(client_factory())
    assert await survivor.sweep_expired() >= 1

    usage = await survivor.usage(tenant_id=tenant, user_id=user)
    assert usage.reserved_usd == pytest.approx(0.0, abs=1e-6)
    assert usage.unknown_usd == pytest.approx(0.6, abs=1e-6), "custo órfão vira desconhecido"
    still_open = await client_factory().hexists("aesa:budget:reservations", reservation.id)
    assert still_open == 0, "a reserva órfã não pode continuar presa"


async def test_settle_is_idempotent_across_replicas(client_factory, namespace):
    from aesa_core.distributed import BudgetLimits, RedisBudgetLedger

    tenant, user = _ids(namespace)
    limits = BudgetLimits(user_month_usd=10.0)
    worker = RedisBudgetLedger(client_factory())
    reservation = await worker.reserve(
        tenant_id=tenant, user_id=user, amount_usd=0.3, limits=limits
    )
    recovery = RedisBudgetLedger(client_factory())
    await worker.settle(reservation, actual_usd=0.1)
    await recovery.settle(reservation, actual_usd=0.1)

    usage = await worker.usage(tenant_id=tenant, user_id=user)
    assert usage.spent_usd == pytest.approx(0.1, abs=1e-6)


async def test_rate_limit_bucket_is_shared_between_replicas(client_factory, namespace):
    from aesa_core.distributed import RedisRateLimiter

    key = f"{namespace}:llm"
    limiter_a = RedisRateLimiter(client_factory())
    limiter_b = RedisRateLimiter(client_factory())

    results = await asyncio.gather(
        *(
            (limiter_a if index % 2 else limiter_b).allow(key, limit=6, window_seconds=60)
            for index in range(20)
        )
    )
    assert sum(1 for ok, _ in results if ok) == 6


async def test_lease_fences_the_previous_owner_across_replicas(client_factory, namespace):
    """Dois workers disputando o mesmo run: só um executa, e o antigo é barrado."""
    from aesa_core.distributed import LeaseManager

    run_id = f"{namespace}:run"
    manager_a = LeaseManager(client_factory(), ttl_seconds=60)
    manager_b = LeaseManager(client_factory(), ttl_seconds=60)

    first = await manager_a.acquire(run_id, "worker-a")
    contested = await manager_b.acquire(run_id, "worker-b")
    assert first is not None
    assert contested is None
    assert await manager_b.is_current(first) is True

    await manager_a.release(first)
    second = await manager_b.acquire(run_id, "worker-b")
    assert second is not None
    assert second.fence > first.fence
    assert await manager_a.is_current(first) is False, "fencing barra o dono antigo"


async def test_dead_letter_queue_persists_across_replicas(client_factory, namespace):
    from aesa_core.distributed import DeadLetterQueue

    run_id = f"{namespace}:run"
    producer = DeadLetterQueue(client_factory(), max_attempts=3)
    assert await producer.push(run_id=run_id, tenant_id=namespace, reason="boom", attempts=3)

    inspector = DeadLetterQueue(client_factory(), max_attempts=3)
    items = await inspector.items()
    mine = [item for item in items if item["run_id"] == run_id]
    assert len(mine) == 1 and mine[0]["reason"] == "boom"

    assert await inspector.remove(run_id) is True
    assert [item for item in await producer.items() if item["run_id"] == run_id] == []


async def test_queue_guard_blocks_beyond_capacity_across_replicas(client_factory, namespace):
    from aesa_core.distributed import QueueGuard

    guard_a = QueueGuard(client_factory(), limit=3, ttl_seconds=60, key=f"{namespace}:q")
    guard_b = QueueGuard(client_factory(), limit=3, ttl_seconds=60, key=f"{namespace}:q")
    admitted = await asyncio.gather(
        *((guard_a if index % 2 else guard_b).acquire() for index in range(12))
    )
    assert sum(1 for ok in admitted if ok) == 3
    assert await guard_a.depth() == 3


@pytest.mark.skipif(not PG_URL, reason="defina AESA_TEST_POSTGRES_URL")
async def test_workflow_claim_is_exclusive_in_real_postgres():
    """Dois workers reivindicando o mesmo run em Postgres real.

    O claim é `UPDATE ... WHERE status='queued' RETURNING`: quem chega depois não
    recebe linha nenhuma, então não existe execução dupla por corrida de leitura.
    """
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(PG_URL)
    run_id = f"test-claim-{uuid.uuid4().hex[:12]}"
    session_id = f"test-session-{uuid.uuid4().hex[:12]}"
    tenant_id = "tenant-acme"
    async with engine.connect() as probe:
        user_id = (
            await probe.execute(text("SELECT id FROM users WHERE tenant_id='tenant-acme' LIMIT 1"))
        ).scalar_one()
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO sessions "
                    "(id, tenant_id, user_id, title, status, created_at, updated_at) "
                    "VALUES (:id, :tenant, :user, 'claim', 'open', now(), now())"
                ),
                {"id": session_id, "tenant": tenant_id, "user": user_id},
            )
            await conn.execute(
                text(
                    "INSERT INTO workflow_runs "
                    "(id, tenant_id, session_id, user_id, status, current_node, state, "
                    "iterations, started_at) "
                    "VALUES (:id, :tenant, :session, :user, 'queued', 'queued', "
                    "'{}'::json, 0, now())"
                ),
                {"id": run_id, "tenant": tenant_id, "session": session_id, "user": user_id},
            )

        async def claim() -> bool:
            async with engine.begin() as conn:
                row = (
                    await conn.execute(
                        text(
                            "UPDATE workflow_runs SET status='running' "
                            "WHERE id=:id AND status='queued' RETURNING id"
                        ),
                        {"id": run_id},
                    )
                ).first()
                return row is not None

        results = await asyncio.gather(*(claim() for _ in range(8)))
        assert sum(1 for ok in results if ok) == 1
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM workflow_runs WHERE id=:id"), {"id": run_id})
            await conn.execute(text("DELETE FROM sessions WHERE id=:id"), {"id": session_id})
        await engine.dispose()
