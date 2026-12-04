"""Injeção de falhas controlada para o Failure Lab (somente ambiente de demo).

O objetivo é provocar, de forma **isolada e reversível**, os modos de falha que
importam para a resiliência: provedor lento, provedor fora do ar, rate limit,
timeout, resposta inválida e falha de ferramenta.

Três decisões de projeto:

1. O perfil vive no Redis, num campo por tenant, com TTL. Duas réplicas de API e
   o worker enxergam a mesma falha — sem isso o "laboratório" mentiria.
2. Desligado por padrão (`demo_faults_enabled`). Em produção, nem o endpoint nem
   a leitura do perfil existem.
3. A falha injetada nunca cria evidência falsa: toda resposta nessas condições é
   marcada como `simulated=True` e o evento é registrado, para que nenhum painel
   conte uma inferência simulada como real.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any

FAULT_KEY = "aesa:faults:{tenant_id}"

# Modos suportados pelo laboratório. A ordem é a que a interface exibe.
FAULT_MODES: dict[str, str] = {
    "slow": "LLM lento (latência artificial antes da resposta)",
    "unavailable": "LLM indisponível (erro 503 do provedor)",
    "rate_limit": "Rate limit do provedor (429)",
    "timeout": "Timeout da chamada ao provedor",
    "invalid": "Resposta inválida do provedor (JSON quebrado)",
    "tool_failure": "Falha de ferramenta no sandbox",
    "budget_block": "Orçamento esgotado (bloqueio de inferência)",
    "queue_saturated": "Fila saturada (backpressure)",
}


@dataclass
class FaultProfile:
    """Perfil ativo de um tenant. Vazio = nenhuma falha injetada."""

    mode: str = ""
    delay_ms: int = 0
    expires_at: float = 0.0
    created_by: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def active(self) -> bool:
        return bool(self.mode) and (self.expires_at == 0 or self.expires_at > time.time())

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "active": self.active}


class FaultInjector:
    """Perfil de falha por tenant, em Redis quando disponível."""

    def __init__(self, store: Any | None = None) -> None:
        self._store = store
        self._memory: dict[str, FaultProfile] = {}

    async def load(self, tenant_id: str) -> FaultProfile:
        if self._store is None:
            profile = self._memory.get(tenant_id)
            return profile if profile and profile.active else FaultProfile()
        raw = await self._store.get(FAULT_KEY.format(tenant_id=tenant_id))
        if not raw:
            return FaultProfile()
        try:
            profile = FaultProfile(**json.loads(raw))
        except (json.JSONDecodeError, TypeError):
            return FaultProfile()
        return profile if profile.active else FaultProfile()

    async def set(self, tenant_id: str, profile: FaultProfile, ttl_seconds: int = 900) -> None:
        profile.expires_at = time.time() + ttl_seconds if ttl_seconds else 0.0
        if self._store is None:
            self._memory[tenant_id] = profile
            return
        await self._store.set(
            FAULT_KEY.format(tenant_id=tenant_id),
            json.dumps(asdict(profile)),
            ex=ttl_seconds or None,
        )

    async def clear(self, tenant_id: str) -> None:
        if self._store is None:
            self._memory.pop(tenant_id, None)
            return
        await self._store.delete(FAULT_KEY.format(tenant_id=tenant_id))

    async def active_profile(self, tenant_id: str) -> FaultProfile:
        return await self.load(tenant_id)
