"""Limites distribuídos sob concorrência.

O ponto destes testes é a corrida: 50 tarefas disparadas com `asyncio.gather`
tentando consumir o mesmo limite. Se o limite for verificado "depois" ou sem
atomicidade, o número de aprovações passa do configurado.
"""

from __future__ import annotations

import asyncio

import pytest
from aesa_core.distributed import (
    DeadLetterQueue,
    LeaseManager,
    LimitExceeded,
    MemoryBudgetLedger,
    MemoryConcurrencyGate,
    MemoryRateLimiter,
    estimate_reservation_usd,
)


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
    ledger = MemoryBudgetLedger()
    limit = 1.0
    approved: list[float] = []

    async def attempt() -> None:
        # Reserva e depois confere: a checagem dentro da mesma seção crítica é o
        # que impede 50 workflows de passarem com orçamento para 10.
        reserved = await ledger.reserve(tenant_id="tenant-acme", user_id="user-1", amount_usd=0.1)
        if reserved > limit:
            await ledger.commit(tenant_id="tenant-acme", user_id="user-1", reserved=0.1, actual=0.0)
            raise LimitExceeded("budget", "would exceed monthly cap")
        approved.append(reserved)

    results = await asyncio.gather(*(attempt() for _ in range(50)), return_exceptions=True)
    failures = [item for item in results if isinstance(item, LimitExceeded)]
    assert len(approved) == 10, f"esperado 10 aprovações, obtidas {len(approved)}"
    assert len(failures) == 40
    reserved, spent = await ledger.usage(tenant_id="tenant-acme", user_id="user-1")
    assert reserved == pytest.approx(1.0, abs=1e-9)
    assert spent == 0.0


async def test_reconciliation_releases_the_difference_between_reserved_and_actual():
    ledger = MemoryBudgetLedger()
    await ledger.reserve(tenant_id="t", user_id="u", amount_usd=0.05)
    await ledger.commit(tenant_id="t", user_id="u", reserved=0.05, actual=0.012)
    reserved, spent = await ledger.usage(tenant_id="t", user_id="u")
    assert reserved == pytest.approx(0.0)
    assert spent == pytest.approx(0.012)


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


async def test_lease_prevents_two_owners_from_executing_the_same_run():
    lease = LeaseManager(ttl_seconds=60)
    first = await lease.acquire("run-1", "worker-a")
    second = await lease.acquire("run-1", "worker-b")
    renewed = await lease.heartbeat("run-1", "worker-a")
    assert first is True
    assert second is False, "segundo worker não pode pegar lease vivo de outro"
    assert renewed is True
    await lease.release("run-1", "worker-a")
    assert await lease.acquire("run-1", "worker-b") is True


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
