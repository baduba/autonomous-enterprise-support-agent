from __future__ import annotations

import asyncio
import hashlib
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from aesa_core.config import Settings
from aesa_core.telemetry import FAULT_INJECTIONS, PROVIDER_FAILURES

from .base import DecisionContext, LLMProvider, LLMReply, ProviderError
from .cli_chat import CliChatProvider
from .litellm_provider import LiteLLMProvider
from .openai_compat import OpenAICompatibleProvider
from .simulated import SimulatedProvider


class LLMCache(Protocol):
    async def get(self, key: str) -> LLMReply | None: ...
    async def set(self, key: str, value: LLMReply, ttl: int) -> None: ...


class InMemoryLLMCache:
    def __init__(self) -> None:
        self._items: dict[str, tuple[float, LLMReply]] = {}

    async def get(self, key: str) -> LLMReply | None:
        item = self._items.get(key)
        if not item:
            return None
        expires_at, value = item
        if expires_at < time.time():
            self._items.pop(key, None)
            return None
        return value

    async def set(self, key: str, value: LLMReply, ttl: int) -> None:
        if len(self._items) > 2000:
            self._items.clear()
        self._items[key] = (time.time() + ttl, value)


@dataclass
class CircuitBreaker:
    threshold: int = 3
    cooldown_seconds: int = 60
    failures: int = 0
    opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        if self.opened_at is None:
            return False
        if time.time() - self.opened_at >= self.cooldown_seconds:
            self.opened_at = None
            self.failures = 0
            return False
        return True

    def record_failure(self) -> None:
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.time()

    def record_success(self) -> None:
        self.failures = 0
        self.opened_at = None


@dataclass
class RouteResult:
    reply: LLMReply
    provider_name: str
    degraded: bool = False
    notes: list[str] = field(default_factory=list)
    fallback_chain: list[str] = field(default_factory=list)


class LLMRouter:
    """Model routing, caching, budget guard and provider fallback.

    The router never decides policy; it only chooses which reasoning backend to use
    and records usage. When every real provider fails or the budget is exhausted it
    degrades to the simulated provider and says so explicitly.
    """

    def __init__(self, settings: Settings, cache: LLMCache | None = None):
        self.settings = settings
        self.cache = cache or InMemoryLLMCache()
        self.faults: Any = None
        self._breakers: dict[str, CircuitBreaker] = {}
        self._simulated = SimulatedProvider()
        self._providers: list[LLMProvider] = self._build_providers()

    def _build_providers(self) -> list[LLMProvider]:
        mode = self.settings.llm_mode.lower()
        if mode == "litellm":
            return [
                LiteLLMProvider(
                    model,
                    timeout=self.settings.llm_timeout_seconds,
                    max_tokens=self.settings.llm_max_output_tokens,
                )
                for model in self.settings.allowed_models
            ]
        if mode == "openai":
            return [
                OpenAICompatibleProvider(
                    base_url=self.settings.llm_base_url,
                    model=model,
                    api_key=self.settings.llm_api_key or None,
                    auth_header=self.settings.llm_auth_header,
                    auth_prefix=self.settings.llm_auth_prefix,
                    timeout=self.settings.llm_timeout_seconds,
                    max_tokens=self.settings.llm_max_output_tokens,
                    max_retries=self.settings.llm_max_retries,
                    retry_base_seconds=self.settings.llm_retry_base_seconds,
                )
                for model in self.settings.allowed_models
            ]
        if mode == "cli":
            return [
                CliChatProvider(
                    self.settings.llm_cli_command, timeout=self.settings.llm_cli_timeout_seconds
                )
            ]
        return []

    def model_for(self, context: DecisionContext) -> str:
        """Modelo efetivamente usado nesta etapa (não o modo do provider)."""
        if getattr(self.settings, "llm_mode", "") == "simulated":
            return "simulated/deterministic"
        return self._model_for_stage(context)

    def _model_for_stage(self, context: DecisionContext) -> str:
        models = self.settings.allowed_models or ["simulated/deterministic"]
        if context.stage == "classify":
            return models[0]
        return models[-1]

    @staticmethod
    def _cache_key(context: DecisionContext, provider_name: str) -> str:
        payload = (
            f"{provider_name}|{context.stage}|{context.user_message}|{context.role}|"
            f"{context.intent_hint}|{len(context.evidence)}"
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    async def decide(
        self, context: DecisionContext, *, budget_exceeded: bool = False
    ) -> RouteResult:
        notes: list[str] = []
        if self.settings.llm_mode.lower() == "simulated":
            reply = await self._simulated.decide(context)
            return RouteResult(reply=reply, provider_name="simulated", notes=["mode=simulated"])
        if budget_exceeded:
            notes.append("budget_exceeded: real providers disabled for this month")
            reply = await self._simulated.decide(context)
            reply.usage.simulated = True
            return RouteResult(
                reply=reply, provider_name="budget-guard", degraded=True, notes=notes
            )

        fault = await self._fault_profile(context)
        chain: list[str] = []
        for provider in self._providers:
            provider_key = getattr(provider, "model", provider.name)
            breaker = self._breakers.setdefault(provider_key, CircuitBreaker())
            if breaker.is_open:
                notes.append(f"circuit_open:{provider_key}")
                chain.append(f"{provider_key}:circuit_open")
                continue
            key = self._cache_key(context, provider.name)
            # Falha injetada nunca é servida do cache: cachear um outage faria o
            # experimento "passar" sem exercitar o caminho de erro.
            if fault is None:
                cached = await self.cache.get(key)
                if cached is not None:
                    cached.usage.cached = True
                    notes.append("cache_hit")
                    return RouteResult(
                        reply=cached,
                        provider_name=provider.name,
                        notes=notes,
                        fallback_chain=chain,
                    )
            try:
                if fault is not None:
                    await self._apply_fault(fault)
                    notes.append(f"fault={fault.mode}")
                reply = await provider.decide(context)
                breaker.record_success()
                await self.cache.set(key, reply, self.settings.llm_cache_ttl_seconds)
                return RouteResult(
                    reply=reply, provider_name=provider.name, notes=notes, fallback_chain=chain
                )
            except ProviderError as exc:
                breaker.record_failure()
                PROVIDER_FAILURES.labels(provider=provider.name).inc()
                notes.append(f"provider_failed:{provider_key}:{str(exc)[:120]}")
                chain.append(f"{provider_key}:failed")
                continue
        notes.append("all_providers_failed: falling back to simulated provider")
        reply = await self._simulated.decide(context)
        reply.usage.simulated = True
        return RouteResult(
            reply=reply, provider_name="simulated", degraded=True, notes=notes, fallback_chain=chain
        )

    async def _fault_profile(self, context: DecisionContext) -> Any:
        """Perfil de falha do Failure Lab para o tenant do contexto, se ativo."""
        if not getattr(self.settings, "demo_faults_enabled", False) or self.faults is None:
            return None
        profile = await self.faults.load(str(context.tenant_id or ""))
        return profile if profile.active else None

    async def _apply_fault(self, profile: Any) -> None:
        """Falha injetada **dentro** do laço de providers.

        Aplicar aqui é o que importa: o erro passa pelo mesmo circuito do mundo
        real (breaker, fallback, evento `degraded`). Injetar fora do laço provaria
        apenas que `raise` funciona.
        """
        mode = profile.mode
        FAULT_INJECTIONS.labels(mode=mode).inc()
        if mode == "slow":
            await asyncio.sleep(min(profile.delay_ms, 60_000) / 1000)
            return
        if mode == "timeout":
            await asyncio.sleep(min(profile.delay_ms or 1000, 60_000) / 1000)
            raise ProviderError(f"injected timeout after {profile.delay_ms or 1000} ms")
        if mode == "unavailable":
            raise ProviderError("injected provider outage (503)")
        if mode == "rate_limit":
            raise ProviderError("injected provider rate limit (429)")
        if mode == "invalid":
            raise ProviderError("injected invalid provider payload (200 with broken JSON)")

    def circuit_snapshot(self) -> dict[str, Any]:
        return {
            key: {"open": breaker.is_open, "failures": breaker.failures}
            for key, breaker in self._breakers.items()
        }
