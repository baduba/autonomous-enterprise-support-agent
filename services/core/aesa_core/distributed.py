"""Primitivas distribuídas: limites, orçamento, concorrência, leases e DLQ.

Cada primitiva existe porque um limite em memória vira N × limite quando há N
réplicas. Todas têm implementação Redis (produção) e em memória (testes), atrás da
mesma interface, e a versão Redis usa **scripts Lua** onde a atomicidade importa:
"reservar e checar" em duas idas ao Redis é uma corrida, mesmo com pipeline.

Vocabulário de evidência:
- *reserva*: valor preso antes da inferência, com id e expiração;
- *liquidado*: reserva convertida em custo medido (ou desconhecido) após a resposta;
- *desconhecido*: chamada cujo custo não pôde ser confirmado; é contabilizado no
  orçamento (conservador) e reportado separado, com reconciliação documentada.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
import uuid
from collections import defaultdict, deque
from dataclasses import asdict, dataclass
from typing import Any, Protocol

DEFAULT_RESERVATION_TTL = 120


class LimitExceeded(RuntimeError):
    """Limite duro atingido (não é erro do provider)."""

    def __init__(self, scope: str, detail: str, *, retry_after: int = 0) -> None:
        super().__init__(f"{scope}: {detail}")
        self.scope = scope
        self.detail = detail
        self.retry_after = retry_after


# --------------------------------------------------------------------- limitador
class RateLimiter(Protocol):
    async def allow(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]: ...


class MemoryRateLimiter:
    """Janela deslizante em processo (testes e demo sem Redis)."""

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
    """Janela deslizante com ZSET; a decisão é atômica no script Lua."""

    _SCRIPT = """
    local key = KEYS[1]
    local now = tonumber(ARGV[1])
    local window = tonumber(ARGV[2])
    local limit = tonumber(ARGV[3])
    local member = ARGV[4]
    redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
    local count = redis.call('ZCARD', key)
    if count >= limit then
      local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
      local retry = window
      if oldest[2] then retry = math.ceil(window - (now - tonumber(oldest[2]))) end
      return {0, retry}
    end
    redis.call('ZADD', key, now, member)
    redis.call('EXPIRE', key, window + 1)
    return {1, 0}
    """

    def __init__(self, redis: Any) -> None:
        self._redis = redis
        self._sha: str | None = None

    async def _eval(self, *, key: str, now: float, window: int, limit: int, member: str):
        if self._sha is None:
            self._sha = await self._redis.script_load(self._SCRIPT)
        try:
            return await self._redis.evalsha(self._sha, 1, key, now, window, limit, member)
        except Exception:  # noqa: BLE001 - NOSCRIPT após restart/failover do Redis
            self._sha = await self._redis.script_load(self._SCRIPT)
            return await self._redis.evalsha(self._sha, 1, key, now, window, limit, member)

    async def allow(self, key: str, *, limit: int, window_seconds: int) -> tuple[bool, int]:
        allowed, retry = await self._eval(
            key=f"aesa:rl:{key}",
            now=time.time(),
            window=window_seconds,
            limit=limit,
            member=f"{time.time()}:{uuid.uuid4().hex[:8]}",
        )
        return bool(int(allowed)), int(retry)


# --------------------------------------------------------------------- orçamento
@dataclass(frozen=True)
class BudgetLimits:
    """Teto por usuário/tenant em duas janelas (dia e mês). Zero = sem teto."""

    user_day_usd: float = 0.0
    user_month_usd: float = 0.0
    tenant_day_usd: float = 0.0
    tenant_month_usd: float = 0.0

    def as_args(self) -> tuple[float, float, float, float]:
        return (
            self.user_day_usd,
            self.user_month_usd,
            self.tenant_day_usd,
            self.tenant_month_usd,
        )


@dataclass(frozen=True)
class Reservation:
    id: str
    tenant_id: str
    user_id: str
    amount_usd: float
    day: str
    month: str
    expires_at: float


@dataclass
class BudgetUsage:
    reserved_usd: float = 0.0
    spent_usd: float = 0.0
    unknown_usd: float = 0.0
    day_reserved_usd: float = 0.0
    day_spent_usd: float = 0.0

    def as_dict(self) -> dict[str, float]:
        return asdict(self)


def _periods(now: float | None = None) -> tuple[str, str]:
    stamp = time.gmtime(now)
    return time.strftime("%Y-%m-%d", stamp), time.strftime("%Y-%m", stamp)


def _keys(tenant_id: str, user_id: str) -> tuple[str, str, str, str, str, str]:
    day, month = _periods()
    user = f"aesa:budget:user:{tenant_id}:{user_id}"
    tenant = f"aesa:budget:tenant:{tenant_id}"
    return (
        f"{month}:{user}",
        f"{month}:{tenant}",
        f"{day}:{user}",
        f"{day}:{tenant}",
        user,
        tenant,
    )


class BudgetLedger(Protocol):
    async def reserve(
        self,
        *,
        tenant_id: str,
        user_id: str,
        amount_usd: float,
        limits: BudgetLimits,
        ttl_seconds: int = DEFAULT_RESERVATION_TTL,
    ) -> Reservation | None: ...

    async def settle(self, reservation: Reservation, *, actual_usd: float | None) -> None: ...

    async def usage(self, *, tenant_id: str, user_id: str) -> BudgetUsage: ...

    async def sweep_expired(self) -> int: ...

    async def pending(self) -> int: ...


class _LedgerBase:
    """Semântica compartilhada: a versão em memória precisa espelhar a Lua."""

    @staticmethod
    def _denied(
        limits: BudgetLimits,
        *,
        user_day: float,
        user_month: float,
        tenant_day: float,
        tenant_month: float,
        amount: float,
    ) -> str | None:
        checks = (
            ("user_day", limits.user_day_usd, user_day),
            ("user_month", limits.user_month_usd, user_month),
            ("tenant_day", limits.tenant_day_usd, tenant_day),
            ("tenant_month", limits.tenant_month_usd, tenant_month),
        )
        for scope, limit, used in checks:
            if limit and used + amount > limit:
                return scope
        return None


class MemoryBudgetLedger(_LedgerBase):
    """Reserva atômica em memória. Espelha a Lua, inclusive expiração."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._reserved: dict[tuple[str, str], float] = defaultdict(float)
        self._spent: dict[tuple[str, str], float] = defaultdict(float)
        self._unknown: dict[tuple[str, str], float] = defaultdict(float)
        self._day_reserved: dict[tuple[str, str], float] = defaultdict(float)
        self._day_spent: dict[tuple[str, str], float] = defaultdict(float)
        self._reservations: dict[str, Reservation] = {}
        self._tenant_reserved: dict[str, float] = defaultdict(float)
        self._tenant_spent: dict[str, float] = defaultdict(float)
        self._tenant_day_reserved: dict[str, float] = defaultdict(float)
        self._tenant_day_spent: dict[str, float] = defaultdict(float)

    async def reserve(
        self,
        *,
        tenant_id: str,
        user_id: str,
        amount_usd: float,
        limits: BudgetLimits,
        ttl_seconds: int = DEFAULT_RESERVATION_TTL,
    ) -> Reservation | None:
        amount = max(0.0, amount_usd)
        async with self._lock:
            key = (tenant_id, user_id)
            if (
                self._denied(
                    limits,
                    user_day=self._day_reserved[key] + self._day_spent[key],
                    user_month=self._reserved[key] + self._spent[key],
                    tenant_day=(
                        self._tenant_day_reserved[tenant_id] + self._tenant_day_spent[tenant_id]
                    ),
                    tenant_month=(self._tenant_reserved[tenant_id] + self._tenant_spent[tenant_id]),
                    amount=amount,
                )
                is not None
            ):
                return None
            self._reserved[key] += amount
            self._day_reserved[key] += amount
            self._tenant_reserved[tenant_id] += amount
            self._tenant_day_reserved[tenant_id] += amount
            day, month = _periods()
            reservation = Reservation(
                id=uuid.uuid4().hex,
                tenant_id=tenant_id,
                user_id=user_id,
                amount_usd=amount,
                day=day,
                month=month,
                expires_at=time.time() + ttl_seconds,
            )
            self._reservations[reservation.id] = reservation
            return reservation

    async def settle(self, reservation: Reservation, *, actual_usd: float | None) -> None:
        async with self._lock:
            self._settle_locked(reservation, actual_usd)

    def _settle_locked(self, reservation: Reservation, actual_usd: float | None) -> None:
        # Idempotente: um worker que liquida e morre antes de registrar pode ser
        # recuperado e liquidar de novo. A segunda liquidação não cobra nada.
        if self._reservations.pop(reservation.id, None) is None:
            return
        key = (reservation.tenant_id, reservation.user_id)
        amount = reservation.amount_usd
        self._reserved[key] = max(0.0, self._reserved[key] - amount)
        self._day_reserved[key] = max(0.0, self._day_reserved[key] - amount)
        self._tenant_reserved[reservation.tenant_id] = max(
            0.0, self._tenant_reserved[reservation.tenant_id] - amount
        )
        self._tenant_day_reserved[reservation.tenant_id] = max(
            0.0, self._tenant_day_reserved[reservation.tenant_id] - amount
        )
        charge = amount if actual_usd is None else max(0.0, actual_usd)
        self._spent[key] += charge
        self._day_spent[key] += charge
        self._tenant_spent[reservation.tenant_id] += charge
        self._tenant_day_spent[reservation.tenant_id] += charge
        if actual_usd is None:
            self._unknown[key] += amount

    def _usage_locked(self, tenant_id: str, user_id: str) -> BudgetUsage:
        key = (tenant_id, user_id)
        return BudgetUsage(
            reserved_usd=self._reserved[key],
            spent_usd=self._spent[key],
            unknown_usd=self._unknown[key],
            day_reserved_usd=self._day_reserved[key],
            day_spent_usd=self._day_spent[key],
        )

    async def usage(self, *, tenant_id: str, user_id: str) -> BudgetUsage:
        async with self._lock:
            return self._usage_locked(tenant_id, user_id)

    async def sweep_expired(self) -> int:
        now = time.time()
        async with self._lock:
            expired = [item for item in self._reservations.values() if item.expires_at <= now]
            for item in expired:
                # Reserva órfã (worker morreu): cobra o valor reservado como
                # desconhecido — nunca devolve orçamento sem evidência.
                self._settle_locked(item, None)
            return len(expired)

    async def pending(self) -> int:
        async with self._lock:
            return len(self._reservations)


class RedisBudgetLedger(_LedgerBase):
    """Reserva atômica em Lua: checar e incrementar na mesma operação.

    Um `reserve` seguido de leitura em outra ida ao Redis permite que duas réplicas
    vejam o mesmo total abaixo do teto e ambas passem — por isso o script.
    """

    # KEYS: 1 mês/user/reservado, 2 mês/user/gasto, 3 mês/tenant/reservado,
    #       4 mês/tenant/gasto, 5 dia/user/reservado, 6 dia/tenant/reservado,
    #       7 dia/user/gasto, 8 dia/tenant/gasto, 9 hash de reservas
    # ARGV: valor, limites (user_dia, user_mes, tenant_dia, tenant_mes), ttl_s,
    #       id da reserva, payload
    _RESERVE = """
    local amount = tonumber(ARGV[1])
    local user_day = tonumber(ARGV[2])
    local user_month = tonumber(ARGV[3])
    local tenant_day = tonumber(ARGV[4])
    local tenant_month = tonumber(ARGV[5])
    local limits = {user_month, tenant_month, user_day, tenant_day}
    local used = {
      tonumber(redis.call('GET', KEYS[1]) or '0') + tonumber(redis.call('GET', KEYS[2]) or '0'),
      tonumber(redis.call('GET', KEYS[3]) or '0') + tonumber(redis.call('GET', KEYS[4]) or '0'),
      tonumber(redis.call('GET', KEYS[5]) or '0') + tonumber(redis.call('GET', KEYS[7]) or '0'),
      tonumber(redis.call('GET', KEYS[6]) or '0') + tonumber(redis.call('GET', KEYS[8]) or '0'),
    }
    local names = {'user_month', 'tenant_month', 'user_day', 'tenant_day'}
    for i = 1, 4 do
      if limits[i] > 0 and used[i] + amount > limits[i] then
        return {0, names[i], tostring(used[i])}
      end
    end
    for _, k in ipairs({KEYS[1], KEYS[3], KEYS[5], KEYS[6]}) do
      redis.call('INCRBYFLOAT', k, amount)
      -- TTL dos contadores é o do bucket (40 dias), nunca o da reserva: amarrar
      -- ao TTL da reserva zerava o orçamento mensal depois de algumas horas.
      redis.call('EXPIRE', k, 3456000)
    end
    redis.call('HSET', KEYS[9], ARGV[7], ARGV[8])
    redis.call('EXPIRE', KEYS[9], 3456000)
    return {1, 'ok', '0'}
    """

    # KEYS: 1..8 como acima, 9 hash de reservas, 10 hash de desconhecidos
    # ARGV: valor reservado, custo real (ou 'nil'), id da reserva, campo do hash
    _SETTLE = """
    if redis.call('HEXISTS', KEYS[9], ARGV[3]) == 0 then return -1 end
    local amount = tonumber(ARGV[1])
    local charge = amount
    if ARGV[2] ~= 'nil' then charge = tonumber(ARGV[2]) end
    for _, k in ipairs({KEYS[1], KEYS[3], KEYS[5], KEYS[6]}) do
      redis.call('INCRBYFLOAT', k, -amount)
    end
    for _, k in ipairs({KEYS[2], KEYS[4], KEYS[7], KEYS[8]}) do
      redis.call('INCRBYFLOAT', k, charge)
    end
    if ARGV[2] == 'nil' then
      redis.call('HINCRBYFLOAT', KEYS[10], ARGV[4], amount)
      redis.call('EXPIRE', KEYS[10], 3456000)
    end
    redis.call('HDEL', KEYS[9], ARGV[3])
    return charge
    """

    def __init__(self, redis: Any, *, ttl_seconds: int = 60 * 60 * 24 * 40) -> None:
        self._redis = redis
        self._ttl = ttl_seconds
        self._reserve_sha: str | None = None
        self._settle_sha: str | None = None

    @staticmethod
    def _key_set(tenant_id: str, user_id: str, *, now: float | None = None) -> list[str]:
        stamp = time.gmtime(now)
        day = time.strftime("%Y-%m-%d", stamp)
        month = time.strftime("%Y-%m", stamp)
        user = f"aesa:budget:user:{tenant_id}:{user_id}"
        tenant = f"aesa:budget:tenant:{tenant_id}"
        return [
            f"{month}:{user}:reserved",
            f"{month}:{user}:spent",
            f"{month}:{tenant}:reserved",
            f"{month}:{tenant}:spent",
            f"{day}:{user}:reserved",
            f"{day}:{tenant}:reserved",
            f"{day}:{user}:spent",
            f"{day}:{tenant}:spent",
            "aesa:budget:reservations",
        ]

    async def _script(self, sha_attr: str, script: str) -> str:
        cached = getattr(self, sha_attr)
        if cached is None:
            cached = await self._redis.script_load(script)
            setattr(self, sha_attr, cached)
        return cached

    async def reserve(
        self,
        *,
        tenant_id: str,
        user_id: str,
        amount_usd: float,
        limits: BudgetLimits,
        ttl_seconds: int = DEFAULT_RESERVATION_TTL,
    ) -> Reservation | None:
        amount = max(0.0, amount_usd)
        day, month = _periods()
        reservation = Reservation(
            id=uuid.uuid4().hex,
            tenant_id=tenant_id,
            user_id=user_id,
            amount_usd=amount,
            day=day,
            month=month,
            expires_at=time.time() + ttl_seconds,
        )
        keys = self._key_set(tenant_id, user_id)
        payload = json.dumps(
            {
                "id": reservation.id,
                "tenant_id": tenant_id,
                "user_id": user_id,
                "amount_usd": amount,
                "day": day,
                "month": month,
                "expires_at": reservation.expires_at,
            }
        )
        sha = await self._script("_reserve_sha", self._RESERVE)
        try:
            args = (
                amount,
                limits.user_day_usd,
                limits.user_month_usd,
                limits.tenant_day_usd,
                limits.tenant_month_usd,
                ttl_seconds,
                reservation.id,
                payload,
            )
            result = await self._redis.evalsha(sha, 9, *keys[:9], *args)
        except Exception:  # noqa: BLE001 - NOSCRIPT após restart do Redis
            self._reserve_sha = await self._redis.script_load(self._RESERVE)
            result = await self._redis.evalsha(self._reserve_sha, 9, *keys[:9], *args)
        if int(result[0]) != 1:
            return None
        return reservation

    async def settle(self, reservation: Reservation, *, actual_usd: float | None) -> None:
        keys = self._key_set(reservation.tenant_id, reservation.user_id)
        actual = "nil" if actual_usd is None else max(0.0, actual_usd)
        sha = await self._script("_settle_sha", self._SETTLE)
        await self._redis.evalsha(
            sha,
            10,
            *keys[:8],
            "aesa:budget:reservations",
            "aesa:budget:unknown",
            reservation.amount_usd,
            actual,
            reservation.id,
            f"{reservation.tenant_id}:{reservation.user_id}",
        )

    async def usage(self, *, tenant_id: str, user_id: str) -> BudgetUsage:
        keys = self._key_set(tenant_id, user_id)
        values = await self._redis.mget(keys[:8])
        (
            reserved,
            spent,
            _tenant_reserved,
            _tenant_spent,
            day_reserved,
            _day_tenant,
            day_spent,
            _,
        ) = values
        unknown = await self._redis.hget("aesa:budget:unknown", f"{tenant_id}:{user_id}")
        return BudgetUsage(
            reserved_usd=float(reserved or 0.0),
            spent_usd=float(spent or 0.0),
            unknown_usd=float(unknown or 0.0),
            day_reserved_usd=float(day_reserved or 0.0),
            day_spent_usd=float(day_spent or 0.0),
        )

    async def sweep_expired(self) -> int:
        raw = await self._redis.hgetall("aesa:budget:reservations")
        now = time.time()
        swept = 0
        for _key, payload in raw.items():
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if float(data.get("expires_at", 0)) > now:
                continue
            reservation = Reservation(
                id=data["id"],
                tenant_id=data["tenant_id"],
                user_id=data["user_id"],
                amount_usd=float(data["amount_usd"]),
                day=data.get("day", ""),
                month=data.get("month", ""),
                expires_at=float(data["expires_at"]),
            )
            # Reserva órfã: cobra como desconhecido e libera o valor preso.
            await self.settle(reservation, actual_usd=None)
            swept += 1
        return swept

    async def pending(self) -> int:
        return int(await self._redis.hlen("aesa:budget:reservations"))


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
    """Semáforo com lease por slot: o slot expira se o worker morrer."""

    def __init__(self, redis: Any) -> None:
        self._redis = redis

    async def acquire(self, key: str, *, limit: int, ttl_seconds: int) -> str | None:
        for slot in range(limit):
            token = uuid.uuid4().hex
            slot_key = f"aesa:gate:{key}:{slot}"
            if await self._redis.set(slot_key, token, nx=True, ex=ttl_seconds):
                return f"{slot}:{token}"
        return None

    async def release(self, key: str, token: str) -> None:
        slot, _, raw = token.partition(":")
        slot_key = f"aesa:gate:{key}:{slot}"
        if await self._redis.get(slot_key) == raw:
            await self._redis.delete(slot_key)


# ------------------------------------------------------------------------ leases
@dataclass(frozen=True)
class Lease:
    run_id: str
    owner: str
    token: str
    fence: int
    expires_at: float


class LeaseManager:
    """Lease por run com *fencing token*.

    O token de fencing é um contador monotônico por run. Quem tem o maior fence é o
    dono; um worker que perdeu a propriedade pode continuar vivo por alguns
    milissegundos, então ele **verifica o fence antes de cada mutação** e aborta se
    outro já assumiu. Sem isso, "lease" seria só um booleano otimista.
    """

    def __init__(self, store: Any | None = None, *, ttl_seconds: int = 120) -> None:
        self._store = store
        self.ttl_seconds = ttl_seconds
        self._memory: dict[str, dict[str, Any]] = {}
        self._fences: dict[str, int] = defaultdict(int)
        self._lock = asyncio.Lock()

    async def acquire(self, run_id: str, owner: str) -> Lease | None:
        if self._store is not None:
            fence = int(await self._store.incr(f"aesa:leasefence:{run_id}"))
            key = f"aesa:lease:{run_id}"
            claimed = await self._store.set(key, f"{owner}:{fence}", nx=True, ex=self.ttl_seconds)
            if not claimed:
                current = await self._store.get(key) or ""
                if not current.startswith(f"{owner}:"):
                    return None
                fence = int(current.split(":", 1)[1])
                await self._store.expire(key, self.ttl_seconds)
            return Lease(run_id, owner, f"{owner}:{fence}", fence, time.time() + self.ttl_seconds)

        async with self._lock:
            entry = self._memory.get(run_id)
            now = time.time()
            if entry is not None and entry["expires_at"] > now and entry["owner"] != owner:
                return None
            self._fences[run_id] += 1
            fence = self._fences[run_id]
            self._memory[run_id] = {
                "owner": owner,
                "fence": fence,
                "expires_at": now + self.ttl_seconds,
            }
            return Lease(run_id, owner, f"{owner}:{fence}", fence, now + self.ttl_seconds)

    async def heartbeat(self, lease: Lease) -> bool:
        if self._store is not None:
            key = f"aesa:lease:{lease.run_id}"
            if (await self._store.get(key)) != lease.token:
                return False
            await self._store.expire(key, self.ttl_seconds)
            return True
        async with self._lock:
            entry = self._memory.get(lease.run_id)
            if entry is None or entry["fence"] != lease.fence:
                return False
            entry["expires_at"] = time.time() + self.ttl_seconds
            return True

    async def is_current(self, lease: Lease) -> bool:
        """Checagem de fencing: o worker ainda é dono deste run?"""
        if self._store is not None:
            return (await self._store.get(f"aesa:lease:{lease.run_id}")) == lease.token
        async with self._lock:
            entry = self._memory.get(lease.run_id)
            return entry is not None and entry["fence"] == lease.fence

    async def force_release(self, run_id: str) -> None:
        """Admin/recovery: derruba o lease de um run abandonado.

        Sem isso, um run requeued ficaria barrado pelo lease do worker morto até
        o TTL expirar.
        """
        if self._store is not None:
            await self._store.delete(f"aesa:lease:{run_id}")
            return
        async with self._lock:
            self._memory.pop(run_id, None)

    async def release(self, lease: Lease) -> None:
        if self._store is not None:
            key = f"aesa:lease:{lease.run_id}"
            if (await self._store.get(key)) == lease.token:
                await self._store.delete(key)
            return
        async with self._lock:
            entry = self._memory.get(lease.run_id)
            if entry is not None and entry["fence"] == lease.fence:
                self._memory.pop(lease.run_id, None)


# ---------------------------------------------------------------------------- DLQ
class DeadLetterQueue:
    """Run que falhou além do limite de tentativas sai da fila ativa.

    Persistente no Redis quando disponível: uma DLQ em memória morre com o processo
    que a contém, que é justamente o processo que costuma falhar.
    """

    def __init__(self, store: Any | None = None, *, max_attempts: int = 3) -> None:
        self._store = store
        self._memory: list[dict[str, Any]] = []
        self.max_attempts = max_attempts

    async def push(self, *, run_id: str, tenant_id: str, reason: str, attempts: int) -> bool:
        if attempts < self.max_attempts:
            return False
        payload = {
            "run_id": run_id,
            "tenant_id": tenant_id,
            "reason": reason[:500],
            "attempts": attempts,
            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        if self._store is not None:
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
            raw = await self._store.lrange("aesa:dlq", 0, -1)
            return [json.loads(item) for item in raw]
        return list(self._memory)

    async def remove(self, run_id: str) -> bool:
        """Reprocessamento administrativo: tira o item da DLQ após reenfileirar."""
        if self._store is not None:
            raw = await self._store.lrange("aesa:dlq", 0, -1)
            for item in raw:
                try:
                    payload = json.loads(item)
                except json.JSONDecodeError:
                    continue
                if payload.get("run_id") == run_id:
                    await self._store.lrem("aesa:dlq", 1, item)
                    return True
            return False
        before = len(self._memory)
        self._memory = [item for item in self._memory if item["run_id"] != run_id]
        return len(self._memory) < before


# ------------------------------------------------------------------ TPM window
class TokenWindow:
    """Janela de tokens por minuto, com reserva antes da chamada e acerto depois.

    Por que reservar (e não só somar no fim): entre reservar e receber a resposta
    existe uma janela em que N chamadas concorrentes já foram despachadas. Se o
    limite for checado apenas com o consumo passado, todas passam e o provedor
    devolve 429 — o estouro vira erro de cliente em vez de bloqueio controlado.

    A reserva é o custo estimado (prompt + teto de saída). Quando a resposta chega,
    `reconcile` ajusta a diferença: gastou menos, devolve; gastou mais, cobra.
    """

    def __init__(self, store: Any | None = None) -> None:
        self._store = store
        self._memory: dict[str, float] = defaultdict(float)
        self._lock = asyncio.Lock()

    @staticmethod
    def key(tenant_id: str, provider: str, model: str, window: str) -> str:
        return f"aesa:tpm:{tenant_id}:{provider}:{model}:{window}"

    async def reserve(self, key: str, *, tokens: int, limit: int, window_seconds: int = 60) -> bool:
        """Reserva `tokens`. False quando o teto já estaria estourado."""
        if limit <= 0:
            return True
        if self._store is None:
            async with self._lock:
                if self._memory[key] + tokens > limit:
                    return False
                self._memory[key] += tokens
                return True
        script = """
        local current = tonumber(redis.call('GET', KEYS[1]) or '0')
        local amount = tonumber(ARGV[1])
        local limit = tonumber(ARGV[2])
        if current + amount > limit then return 0 end
        redis.call('INCRBY', KEYS[1], amount)
        redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3]))
        return 1
        """
        result = await self._store.eval(script, 1, key, tokens, limit, window_seconds * 2)
        return bool(int(result))

    async def reconcile(self, key: str, *, delta: int, window_seconds: int = 60) -> None:
        """Ajusta a reserva pelo consumo real (pode ser negativo)."""
        if delta == 0:
            return
        if self._store is None:
            async with self._lock:
                self._memory[key] = max(0.0, self._memory[key] + delta)
            return
        script = """
        local current = tonumber(redis.call('GET', KEYS[1]) or '0')
        local next = current + tonumber(ARGV[1])
        if next < 0 then next = 0 end
        redis.call('SET', KEYS[1], next, 'EX', tonumber(ARGV[2]))
        return next
        """
        await self._store.eval(script, 1, key, delta, window_seconds * 2)

    async def used(self, key: str) -> float:
        if self._store is None:
            async with self._lock:
                return self._memory.get(key, 0.0)
        return float(await self._store.get(key) or 0)


# ------------------------------------------------------------------ backpressure
class QueueGuard:
    """Contador atômico de admissão: checar e ocupar a vaga na mesma operação."""

    _ACQUIRE = """
    local current = tonumber(redis.call('GET', KEYS[1]) or '0')
    if current >= tonumber(ARGV[1]) then return 0 end
    redis.call('INCR', KEYS[1])
    redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
    return 1
    """

    def __init__(
        self,
        store: Any | None = None,
        *,
        limit: int = 200,
        ttl_seconds: int = 900,
        key: str = "aesa:queue:admitted",
    ) -> None:
        self._store = store
        self.limit = limit
        self.ttl_seconds = ttl_seconds
        self.key = key
        self._admitted = 0
        self._lock = asyncio.Lock()
        self._sha: str | None = None

    async def acquire(self) -> bool:
        if self._store is None:
            async with self._lock:
                if self._admitted >= self.limit:
                    return False
                self._admitted += 1
                return True
        if self._sha is None:
            self._sha = await self._store.script_load(self._ACQUIRE)
        result = await self._store.evalsha(self._sha, 1, self.key, self.limit, self.ttl_seconds)
        return bool(int(result))

    async def release(self) -> None:
        if self._store is None:
            async with self._lock:
                self._admitted = max(0, self._admitted - 1)
            return
        # Nunca deixa o contador negativo.
        await self._store.eval(
            "local v = tonumber(redis.call('GET', KEYS[1]) or '0') "
            "if v > 0 then redis.call('DECR', KEYS[1]) end return v",
            1,
            self.key,
        )

    async def depth(self) -> int:
        if self._store is None:
            return self._admitted
        return int(await self._store.get(self.key) or 0)


def estimate_reservation_usd(
    *,
    prompt_chars: int,
    max_output_tokens: int,
    input_per_million: float,
    output_per_million: float,
) -> float:
    """Reserva conservadora (4 chars/token, teto de saída) antes da inferência."""
    prompt_tokens = math.ceil(prompt_chars / 4)
    return round(
        prompt_tokens / 1_000_000 * input_per_million
        + max_output_tokens / 1_000_000 * output_per_million,
        10,
    )
