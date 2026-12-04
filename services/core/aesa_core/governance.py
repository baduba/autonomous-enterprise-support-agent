"""Store de governança por usuário: overrides de orçamento, modelos e bloqueio.

Vive em Redis para sobreviver ao restart das réplicas; sem Redis cai para memória
do processo (suficiente para testes e execução local). A leitura acontece no
caminho quente da inferência, então o formato é um hash por usuário — uma ida ao
Redis resolve tudo.
"""

from __future__ import annotations

import json
from typing import Any

_USER_KEY = "aesa:governance:user:{tenant}:{user}"
_INFERENCE_KEY = "aesa:governance:inference:{tenant}"


class GovernanceStore:
    def __init__(self, store: Any | None = None) -> None:
        self._store = store
        self._memory: dict[str, dict[str, Any]] = {}
        self._inference: dict[str, bool] = {}

    async def get(self, tenant_id: str, user_id: str) -> dict[str, Any]:
        if self._store is None:
            return dict(self._memory.get(f"{tenant_id}:{user_id}", {}))
        raw = await self._store.get(_USER_KEY.format(tenant=tenant_id, user=user_id))
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}

    async def update(self, tenant_id: str, user_id: str, changes: dict[str, Any]) -> dict:
        key = f"{tenant_id}:{user_id}"
        merged = {**await self.get(tenant_id, user_id), **changes}
        if self._store is None:
            self._memory[key] = merged
            return merged
        await self._store.set(
            _USER_KEY.format(tenant=tenant_id, user=user_id),
            json.dumps(merged),
            ex=60 * 60 * 24 * 40,
        )
        return merged

    async def inference_enabled(self, tenant_id: str) -> bool:
        if self._store is None:
            return self._inference.get(tenant_id, True)
        raw = await self._store.get(_INFERENCE_KEY.format(tenant=tenant_id))
        return raw != "0"

    async def set_inference_enabled(self, tenant_id: str, enabled: bool) -> None:
        if self._store is None:
            self._inference[tenant_id] = enabled
            return
        await self._store.set(
            _INFERENCE_KEY.format(tenant=tenant_id), "1" if enabled else "0", ex=60 * 60 * 24 * 40
        )
