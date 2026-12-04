"""Limites distribuídos sob concorrência.

O ponto destes testes é a corrida: 50 tarefas disparadas com `asyncio.gather`
tentando consumir o mesmo limite. Se o limite for verificado "depois" ou sem
atomicidade, o número de aprovações passa do configurado.
"""

from __future__ import annotations

import asyncio

import pytest
from aesa_core.distributed import (
    BudgetLimits,
    DeadLetterQueue,
    LeaseManager,
    MemoryBudgetLedger,
    MemoryConcurrencyGate,
    MemoryRateLimiter,
    QueueGuard,
    estimate_reservation_usd,
)

LIMITS = BudgetLimits(user_day_usd=10.0, user_month_usd=100.0, tenant_day_usd=50.0)


async def test_rate_limiter_never_exceeds_the_limit_under_race():
    limiter = MemoryRateLimiter()
    results = await asyncio.gather(
        *(limiter.allow("user:1", limit=10, window_seconds=60) for _ in range(50))
    )
    allowed = [ok for ok, _ in results if ok]
    assert len(allowed) == 10


async def test_rate_limiter_is_isolated_per_key():
    limiter = MemoryRateLimiter()
    await limiter.allow("user:1", limit=1, window_seconds=60)
    blocked, _ = await limiter.allow("user:1", limit=1, window_seconds=60)
    other, _ = await limiter.allow("user:2", limit=1, window_seconds=60)
    assert blocked is False and other is True


async def test_budget_reservation_is_atomic_and_blocks_the_overflow():
    """50 workflows disputando 10 reservas de 0,1 com teto de 1,0.

    Antes a checagem era uma leitura separada da escrita, então as 50 passavam.
    Agora o "checar e reservar" é uma única seção crítica.
    """
    ledger = MemoryBudgetLedger()
    limits = BudgetLimits(user_day_usd=1.0, user_month_usd=100.0)

    async def attempt():
        return await ledger.reserve(
            tenant_id="tenant-acme", user_id="user-1", amount_usd=0.1, limits=limits
        )

    results = await asyncio.gather(*(attempt() for _ in range(50)))
    approved = [item for item in results if item is not None]
    assert len(approved) == 10, f"esperado 10 aprovações, obtidas {len(approved)}"
    usage = await ledger.usage(tenant_id="tenant-acme", user_id="user-1")
    assert usage.reserved_usd == pytest.approx(1.0, abs=1e-9)
    assert usage.spent_usd == 0.0
    assert await ledger.pending() == 10


async def test_monthly_limit_still_blocks_when_the_daily_one_has_room():
    ledger = MemoryBudgetLedger()
    limits = BudgetLimits(user_day_usd=100.0, user_month_usd=0.25)
    first = await ledger.reserve(tenant_id="t", user_id="u", amount_usd=0.2, limits=limits)
    blocked = await ledger.reserve(tenant_id="t", user_id="u", amount_usd=0.2, limits=limits)
    assert first is not None and blocked is None


async def test_tenant_limit_is_shared_between_users_of_the_same_tenant():
    ledger = MemoryBudgetLedger()
    limits = BudgetLimits(tenant_day_usd=0.3)
    a = await ledger.reserve(tenant_id="t", user_id="a", amount_usd=0.2, limits=limits)
    b = await ledger.reserve(tenant_id="t", user_id="b", amount_usd=0.2, limits=limits)
    assert a is not None and b is None, "usuário diferente não pode furar o teto do tenant"


async def test_settlement_charges_the_measured_cost_and_releases_the_hold():
    ledger = MemoryBudgetLedger()
    reservation = await ledger.reserve(tenant_id="t", user_id="u", amount_usd=0.05, limits=LIMITS)
    await ledger.settle(reservation, actual_usd=0.012)
    usage = await ledger.usage(tenant_id="t", user_id="u")
    assert usage.reserved_usd == pytest.approx(0.0)
    assert usage.spent_usd == pytest.approx(0.012)
    assert usage.unknown_usd == pytest.approx(0.0)


async def test_unknown_cost_is_charged_conservatively():
    """Custo externo não confirmado: cobra o reservado e marca como desconhecido."""
    ledger = MemoryBudgetLedger()
    reservation = await ledger.reserve(tenant_id="t", user_id="u", amount_usd=0.05, limits=LIMITS)
    await ledger.settle(reservation, actual_usd=None)
    usage = await ledger.usage(tenant_id="t", user_id="u")
    assert usage.spent_usd == pytest.approx(0.05)
    assert usage.unknown_usd == pytest.approx(0.05)


async def test_abandoned_reservation_is_swept_and_charged_as_unknown():
    """Worker morto no meio da inferência: a reserva não pode ficar presa."""
    ledger = MemoryBudgetLedger()
    reservation = await ledger.reserve(
        tenant_id="t", user_id="u", amount_usd=0.4, limits=LIMITS, ttl_seconds=0
    )
    assert reservation is not None
    swept = await ledger.sweep_expired()
    assert swept == 1
    usage = await ledger.usage(tenant_id="t", user_id="u")
    assert usage.reserved_usd == pytest.approx(0.0)
    assert usage.unknown_usd == pytest.approx(0.4)


async def test_double_settle_does_not_double_charge():
    ledger = MemoryBudgetLedger()
    reservation = await ledger.reserve(tenant_id="t", user_id="u", amount_usd=0.05, limits=LIMITS)
    await ledger.settle(reservation, actual_usd=0.01)
    await ledger.settle(reservation, actual_usd=0.01)
    usage = await ledger.usage(tenant_id="t", user_id="u")
    assert usage.spent_usd == pytest.approx(0.01)


async def test_concurrency_gate_caps_parallel_execution():
    gate = MemoryConcurrencyGate()
    active = {"now": 0, "max": 0}
    holder = asyncio.Event()

    async def worker() -> bool:
        token = await gate.acquire("model:gpt", limit=3, ttl_seconds=10)
        if token is None:
            return False
        active["now"] += 1
        active["max"] = max(active["max"], active["now"])
        await asyncio.sleep(0.01)
        active["now"] -= 1
        await gate.release("model:gpt", token)
        return True

    results = await asyncio.gather(*(worker() for _ in range(20)))
    assert active["max"] <= 3
    assert sum(results) <= 20
    holder.set()


async def test_lease_fences_out_the_previous_owner():
    lease = LeaseManager(ttl_seconds=60)
    first = await lease.acquire("run-1", "worker-a")
    second = await lease.acquire("run-1", "worker-b")
    assert first is not None
    assert second is None, "segundo worker não pode pegar lease vivo de outro"
    assert first.fence == 1
    assert await lease.is_current(first) is True
    assert await lease.heartbeat(first) is True
    await lease.release(first)
    third = await lease.acquire("run-1", "worker-b")
    assert third is not None and third.fence == 2


async def test_expired_lease_can_be_taken_and_old_owner_is_no_longer_current():
    lease = LeaseManager(ttl_seconds=0)
    old = await lease.acquire("run-1", "worker-a")
    assert old is not None
    await asyncio.sleep(0)
    new = await lease.acquire("run-1", "worker-b")
    assert new is not None
    assert await lease.is_current(old) is False, "worker antigo precisa ser barrado pelo fencing"
    assert await lease.heartbeat(old) is False
    assert await lease.is_current(new) is True


async def test_queue_guard_admits_up_to_the_limit_under_race():
    guard = QueueGuard(limit=5, ttl_seconds=60)
    admitted = await asyncio.gather(*(guard.acquire() for _ in range(20)))
    assert sum(1 for ok in admitted if ok) == 5
    assert await guard.depth() == 5
    await guard.release()
    assert await guard.depth() == 4


async def test_dead_letter_queue_only_accepts_exhausted_runs():
    dlq = DeadLetterQueue(max_attempts=3)
    assert await dlq.push(run_id="r1", tenant_id="t", reason="boom", attempts=1) is False
    assert await dlq.push(run_id="r1", tenant_id="t", reason="boom", attempts=3) is True
    assert await dlq.size() == 1
    items = await dlq.items()
    assert items[0]["run_id"] == "r1" and items[0]["attempts"] == 3


def test_reservation_never_underestimates_a_long_call():
    small = estimate_reservation_usd(
        prompt_chars=400,
        max_output_tokens=800,
        input_per_million=3.0,
        output_per_million=15.0,
    )
    large = estimate_reservation_usd(
        prompt_chars=40_000,
        max_output_tokens=800,
        input_per_million=3.0,
        output_per_million=15.0,
    )
    assert small > 0 and large > small
    # 40k chars ≈ 10k tokens de entrada a US$3/M = US$0,03 + saída no teto
    assert large == pytest.approx(0.03 + 0.012, rel=0.01)
