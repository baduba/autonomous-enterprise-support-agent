"""Primitivas distribuídas para limites de consumo e concorrência.

Tudo aqui existe porque o processo único deixou de ser premissa: com N réplicas de
API e M de worker, qualquer limite em memória vira N × limite. Cada primitiva tem
uma implementação Redis (produção) e uma em memória (testes e modo demo sem Redis),
atrás da mesma interface.

Princípio comum: **reserva antes, reconcilia depois**. Um limite verificado *depois*
da inferência já gastou o token; a reserva é o que impede a corrida.
"""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections import defaultdict, deque
from typing import Any, Protocol


class LimitExceeded(RuntimeError):
    """Levantada quando um limite duro é atingido (não é erro do provider)."""

    def __init__(self, scope: str, detail: str) -> None:
        super().__init__(f"{scope}: {detail}")
        self.scope = scope
        self.detail = detail


# --------------------------------------------------------------------- limitador
class RateLimiter(Protocol):
    async def allow(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]: ...


class MemoryRateLimiter:
    """Janela deslizante em processo. Suficiente para testes e para demo local."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    async def allow(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        bucket = self._hits[key]
        while bucket and bucket[0] < now - window_seconds:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(window_seconds - (now - bucket[0])))
            return False, retry_after
        bucket.append(now)
        return True, 0


class RedisRateLimiter:
    """Janela deslizante com sorted set: uma chamada atômica por requisição.

    ZREMRANGEBYSCORE + ZCARD + ZADD em pipeline não é atômico entre si, então a
    decisão usa o resultado do ZADD: o membro entra e, se o total passou do limite,
    ele é removido imediatamente. Assim nenhuma requisição "passa" por contagem
    desatualizada de outra réplica.
    """

    def __init__(self, redis: Any) -> None:
        self._redis = redis

    async def allow(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.time()
        redis_key = f"aesa:rl:{key}"
        member = f"{now}:{uuid.uuid4().hex[:8]}"
        pipe = self._redis.pipeline()
        pipe.zremrangebyscore(redis_key, 0, now - window_seconds)
        pipe.zadd(redis_key, {member: now})
        pipe.zcard(redis_key)
        pipe.expire(redis_key, window_seconds + 1)
        results = await pipe.execute()
        count = int(results[2])
        if count <= limit:
            return True, 0
        await self._redis.zrem(redis_key, member)
        return False, window_seconds


# ------------------------------------------------------------------- orçamento
class BudgetLedger(Protocol):
    async def reserve(self, *, tenant_id: str, user_id: str, amount_usd: float) -> float: ...
    async def commit(
        self, *, tenant_id: str, user_id: str, reserved: float, actual: float
    ) -> None: ...
    async def usage(self, *, tenant_id: str, user_id: str) -> tuple[float, float]: ...


class MemoryBudgetLedger:
    """Reserva atômica em memória (asyncio.Lock evita corrida entre workflows)."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._reserved: dict[tuple[str, str], float] = defaultdict(float)
        self._spent: dict[tuple[str, str], float] = defaultdict(float)

    async def reserve(self, *, tenant_id: str, user_id: str, amount_usd: float) -> float:
        async with self._lock:
            key = (tenant_id, user_id)
            self._reserved[key] += max(0.0, amount_usd)
            return self._reserved[key]

    async def commit(self, *, tenant_id: str, user_id: str, reserved: float, actual: float) -> None:
        async with self._lock:
            key = (tenant_id, user_id)
            self._reserved[key] = max(0.0, self._reserved[key] - reserved)
            self._spent[key] += max(0.0, actual)

    async def usage(self, *, tenant_id: str, user_id: str) -> tuple[float, float]:
        async with self._lock:
            key = (tenant_id, user_id)
            return self._reserved[key], self._spent[key]


class RedisBudgetLedger:
    """Reserva com INCRBYFLOAT e reconciliação explícita (commit/reservado→real)."""

    def __init__(self, redis: Any, *, ttl_seconds: int = 60 * 60 * 24 * 45) -> None:
        self._redis = redis
        self._ttl = ttl_seconds

    @staticmethod
    def _keys(tenant_id: str, user_id: str) -> tuple[str, str]:
        month = time.strftime("%Y-%m")
        return (
            f"aesa:budget:{month}:tenant:{tenant_id}:reserved",
            f"aesa:budget:{month}:user:{tenant_id}:{user_id}:reserved",
        )

    async def reserve(self, *, tenant_id: str, user_id: str, amount_usd: float) -> float:
        tenant_key, user_key = self._keys(tenant_id, user_id)
        pipe = self._redis.pipeline()
        pipe.incrbyfloat(tenant_key, max(0.0, amount_usd))
        pipe.expire(tenant_key, self._ttl)
        pipe.incrbyfloat(user_key, max(0.0, amount_usd))
        pipe.expire(user_key, self._ttl)
        results = await pipe.execute()
        return max(float(results[0]), float(results[2]))

    async def commit(self, *, tenant_id: str, user_id: str, reserved: float, actual: float) -> None:
        tenant_key, user_key = self._keys(tenant_id, user_id)
        spent_tenant = f"{tenant_key}:spent"
        spent_user = f"{user_key}:spent"
        pipe = self._redis.pipeline()
        pipe.incrbyfloat(tenant_key, -max(0.0, reserved))
        pipe.incrbyfloat(user_key, -max(0.0, reserved))
        pipe.incrbyfloat(spent_tenant, max(0.0, actual))
        pipe.incrbyfloat(spent_user, max(0.0, actual))
        for key in (spent_tenant, spent_user):
            pipe.expire(key, self._ttl)
        await pipe.execute()

    async def usage(self, *, tenant_id: str, user_id: str) -> tuple[float, float]:
        tenant_key, user_key = self._keys(tenant_id, user_id)
        reserved = float(await self._redis.get(tenant_key) or 0.0)
        spent = float(await self._redis.get(f"{user_key}:spent") or 0.0)
        return reserved, spent


# ------------------------------------------------------------------ concorrência
class ConcurrencyGate(Protocol):
    async def acquire(self, key: str, *, limit: int, ttl_seconds: int) -> str | None: ...
    async def release(self, key: str, token: str) -> None: ...


class MemoryConcurrencyGate:
    def __init__(self) -> None:
        self._active: dict[str, set[str]] = defaultdict(set)

    async def acquire(self, key: str, *, limit: int, ttl_seconds: int) -> str | None:
        active = self._active[key]
        if len(active) >= limit:
            return None
        token = uuid.uuid4().hex
        active.add(token)
        return token

    async def release(self, key: str, token: str) -> None:
        self._active[key].discard(token)


class RedisConcurrencyGate:
    """Semáforo com lease: cada slot é uma chave com TTL (morre com o worker)."""

    def __init__(self, redis: Any) -> None:
        self._redis = redis

    async def acquire(self, key: str, *, limit: int, ttl_seconds: int) -> str | None:
        for slot in range(limit):
            token = uuid.uuid4().hex
            slot_key = f"aesa:gate:{key}:{slot}"
            acquired = await self._redis.set(slot_key, token, nx=True, ex=ttl_seconds)
            if acquired:
                return f"{slot}:{token}"
        return None

    async def release(self, key: str, token: str) -> None:
        slot, _, raw = token.partition(":")
        slot_key = f"aesa:gate:{key}:{slot}"
        current = await self._redis.get(slot_key)
        if current == raw:
            await self._redis.delete(slot_key)


# ------------------------------------------------------------------------- leases
class LeaseManager:
    """Lease por run: só quem tem o lease pode executar (heartbeat renova).

    Substitui "confiar que ninguém mais pegou": se o worker morre, o lease expira e
    outro worker recupera; se está vivo, o lease é renovado e ninguém invade.
    """

    def __init__(self, store: Any | None = None, *, ttl_seconds: int = 120) -> None:
        self._memory: dict[str, tuple[str, float]] = {}
        self._lock = asyncio.Lock()
        self._store = store
        self.ttl_seconds = ttl_seconds

    async def acquire(self, run_id: str, owner: str) -> bool:
        if self._store is not None:
            acquired = await self._store.set(
                f"aesa:lease:{run_id}", owner, nx=True, ex=self.ttl_seconds
            )
            if acquired:
                return True
            current = await self._store.get(f"aesa:lease:{run_id}")
            if current == owner:
                await self._store.expire(f"aesa:lease:{run_id}", self.ttl_seconds)
                return True
            return False
        async with self._lock:
            entry = self._memory.get(run_id)
            now = time.monotonic()
            if entry is None or entry[1] < now or entry[0] == owner:
                self._memory[run_id] = (owner, now + self.ttl_seconds)
                return True
            return False

    async def heartbeat(self, run_id: str, owner: str) -> bool:
        return await self.acquire(run_id, owner)

    async def release(self, run_id: str, owner: str) -> None:
        if self._store is not None:
            current = await self._store.get(f"aesa:lease:{run_id}")
            if current == owner:
                await self._store.delete(f"aesa:lease:{run_id}")
            return
        async with self._lock:
            entry = self._memory.get(run_id)
            if entry and entry[0] == owner:
                self._memory.pop(run_id, None)


# ---------------------------------------------------------------------------- DLQ
class DeadLetterQueue:
    """Run que falhou repetidamente sai da fila ativa e vai para inspeção."""

    def __init__(self, store: Any | None = None, *, max_attempts: int = 3) -> None:
        self._store = store
        self._memory: list[dict[str, Any]] = []
        self.max_attempts = max_attempts

    async def push(self, *, run_id: str, tenant_id: str, reason: str, attempts: int) -> bool:
        payload = {
            "run_id": run_id,
            "tenant_id": tenant_id,
            "reason": reason[:500],
            "attempts": attempts,
        }
        if attempts < self.max_attempts:
            return False
        if self._store is not None:
            import json

            await self._store.rpush("aesa:dlq", json.dumps(payload))
            await self._store.ltrim("aesa:dlq", -1000, -1)
        else:
            self._memory.append(payload)
        return True

    async def size(self) -> int:
        if self._store is not None:
            return int(await self._store.llen("aesa:dlq"))
        return len(self._memory)

    async def items(self) -> list[dict[str, Any]]:
        if self._store is not None:
            import json

            raw = await self._store.lrange("aesa:dlq", 0, -1)
            return [json.loads(item) for item in raw]
        return list(self._memory)


def estimate_reservation_usd(
    *,
    prompt_chars: int,
    max_output_tokens: int,
    input_per_million: float,
    output_per_million: float,
) -> float:
    """Reserva conservadora antes da inferência.

    Usa 4 caracteres por token (estimativa declarada, não medição) e o teto de
    saída configurado, para nunca subestimar o custo de uma chamada longa.
    """
    prompt_tokens = math.ceil(prompt_chars / 4)
    return round(
        prompt_tokens / 1_000_000 * input_per_million
        + max_output_tokens / 1_000_000 * output_per_million,
        10,
    )
