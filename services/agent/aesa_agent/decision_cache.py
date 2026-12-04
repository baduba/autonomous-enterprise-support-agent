"""Cache exato para decisões de classificação.

Regras de segurança deliberadas:

- só `classify` é cacheado: a etapa não escolhe ferramenta nem autoriza mutação;
- a chave inclui o **tenant**, então nunca há reuso de decisão entre tenants;
- TTL curto e tamanho limitado (LRU) para não servir classificação desatualizada;
- injeção detectada continua vencendo o cache (o orquestrador sobrescreve a
  intenção depois da decisão), então um acerto de cache não pode "liberar" um
  pedido hostil.

Cache semântico (similaridade de texto) fica de fora de propósito: exigiria
limiar de confiança e revisão de segurança, e o ganho só aparece com tráfego
repetido de verdade.
"""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from typing import Any

CACHEABLE_STAGES = frozenset({"classify"})


def _normalise(text: str) -> str:
    return " ".join((text or "").lower().split())


class DecisionCache:
    """LRU com TTL, em processo, isolado por tenant."""

    def __init__(self, *, ttl_seconds: float = 600.0, max_entries: int = 512) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._entries: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(tenant_id: str, stage: str, text: str, **dimensions: str) -> str:
        """Chave com todas as dimensões que mudam a decisão.

        Só a mensagem não basta: a mesma frase produz decisões diferentes por papel
        (o que é permitido), por idioma (a resposta), por modelo/versão de prompt
        (o comportamento) e por tenant (isolamento). Qualquer dimensão omitida aqui
        vira reuso indevido.
        """
        material = "|".join(
            [
                tenant_id,
                stage,
                _normalise(text),
                *(f"{name}={dimensions.get(name, '')}" for name in sorted(dimensions)),
            ]
        )
        digest = hashlib.sha256(material.encode()).hexdigest()[:32]
        return f"{tenant_id}:{stage}:{digest}"

    def get(
        self, tenant_id: str, stage: str, text: str, **dimensions: str
    ) -> dict[str, Any] | None:
        if stage not in CACHEABLE_STAGES:
            return None
        cache_key = self.key(tenant_id, stage, text, **dimensions)
        entry = self._entries.get(cache_key)
        if entry is None:
            self.misses += 1
            return None
        stored_at, payload = entry
        if time.monotonic() - stored_at > self.ttl_seconds:
            self._entries.pop(cache_key, None)
            self.misses += 1
            return None
        self._entries.move_to_end(cache_key)
        self.hits += 1
        return payload

    def put(
        self, tenant_id: str, stage: str, text: str, payload: dict[str, Any], **dimensions: str
    ) -> None:
        if stage not in CACHEABLE_STAGES:
            return
        cache_key = self.key(tenant_id, stage, text, **dimensions)
        self._entries[cache_key] = (time.monotonic(), payload)
        self._entries.move_to_end(cache_key)
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def stats(self) -> dict[str, Any]:
        total = self.hits + self.misses
        return {
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 4) if total else 0.0,
            "entries": len(self._entries),
        }
