"""Store de governança por usuário: overrides de orçamento, modelos e bloqueio.

Vive em Redis para sobreviver ao restart das réplicas; sem Redis cai para memória
do processo (suficiente para testes e execução local). A leitura acontece no
caminho quente da inferência, então o formato é um hash por usuário — uma ida ao
Redis resolve tudo.
"""

from __future__ import annotations

import json
import time
from typing import Any

_USER_KEY = "aesa:governance:user:{tenant}:{user}"
_INFERENCE_KEY = "aesa:governance:inference:{tenant}"
_DISABLED_MODELS_KEY = "aesa:governance:models:{tenant}"


class GovernanceStore:
    def __init__(self, store: Any | None = None) -> None:
        self._store = store
        self._memory: dict[str, dict[str, Any]] = {}
        self._inference: dict[str, bool] = {}
        self._disabled: dict[str, set[str]] = {}

    async def get(self, tenant_id: str, user_id: str) -> dict[str, Any]:
        if self._store is None:
            payload = self._memory.get(f"{tenant_id}:{user_id}", {})
            expires_at = payload.get("expires_at")
            if expires_at and float(expires_at) <= time.time():
                self._memory.pop(f"{tenant_id}:{user_id}", None)
                return {}
            return dict(payload)
        raw = await self._store.get(_USER_KEY.format(tenant=tenant_id, user=user_id))
        if not raw:
            return {}
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        expires_at = payload.get("expires_at")
        if expires_at and float(expires_at) <= time.time():
            # Expirado: descarta para não continuar aplicando um limite antigo.
            await self._store.delete(_USER_KEY.format(tenant=tenant_id, user=user_id))
            return {}
        return payload

    async def update(
        self,
        tenant_id: str,
        user_id: str,
        changes: dict[str, Any],
        *,
        ttl_seconds: int = 0,
    ) -> dict:
        """Grava override. `ttl_seconds > 0` faz a configuração **expirar**.

        Sem expiração, um bloqueio temporário ("vou bloquear até acabar a demo")
        vira permanente porque ninguém lembra de reverter.
        """
        key = f"{tenant_id}:{user_id}"
        merged = {**await self.get(tenant_id, user_id), **changes}
        if ttl_seconds > 0:
            merged["expires_at"] = time.time() + ttl_seconds
        if self._store is None:
            self._memory[key] = merged
            return merged
        await self._store.set(
            _USER_KEY.format(tenant=tenant_id, user=user_id),
            json.dumps(merged),
            ex=max(ttl_seconds, 60) if ttl_seconds else 60 * 60 * 24 * 40,
        )
        return merged

    async def disabled_models(self, tenant_id: str) -> set[str]:
        """Modelos desligados pelo administrador para este tenant."""
        if self._store is None:
            return set(self._disabled.get(tenant_id, set()))
        raw = await self._store.smembers(_DISABLED_MODELS_KEY.format(tenant=tenant_id))
        return {item for item in raw if item}

    async def set_model_disabled(self, tenant_id: str, model: str, disabled: bool) -> set[str]:
        if self._store is None:
            models = self._disabled.setdefault(tenant_id, set())
            models.add(model) if disabled else models.discard(model)
            return set(models)
        key = _DISABLED_MODELS_KEY.format(tenant=tenant_id)
        if disabled:
            await self._store.sadd(key, model)
        else:
            await self._store.srem(key, model)
        await self._store.expire(key, 60 * 60 * 24 * 40)
        return await self.disabled_models(tenant_id)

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
