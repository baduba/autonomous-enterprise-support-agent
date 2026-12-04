"""Governança vista de fora: fallback degradado, cache e orçamento.

O router degrada para o provider simulado quando o real falha. Isso é correto para
disponibilidade e **nunca** pode ser apresentado como inferência real nem entrar no
cache como se fosse a decisão do modelo.
"""

from __future__ import annotations

from aesa_agent.providers.base import DecisionContext, ProviderError
from aesa_agent.providers.router import LLMRouter
from aesa_core.config import Settings


class _BrokenProvider:
    name = "broken"

    def __init__(self) -> None:
        self.calls = 0

    async def decide(self, context: DecisionContext):  # noqa: ANN001
        self.calls += 1
        raise ProviderError("provider down")


async def test_degraded_fallback_is_marked_and_never_cached():
    settings = Settings(
        env="test",
        llm_mode="openai",
        llm_base_url="http://mock/v1",
        llm_allowed_models="openai/gpt-4o-mini",
        llm_cache_ttl_seconds=600,
    )
    router = LLMRouter(settings)
    broken = _BrokenProvider()
    router._providers = [broken]  # type: ignore[list-item]

    context = DecisionContext(stage="classify", user_message="conta bloqueada", role="employee")
    first = await router.decide(context)
    assert first.degraded is True
    assert first.provider_name == "simulated"
    assert first.reply.usage.simulated is True

    second = await router.decide(context)
    # Se o fallback tivesse entrado no cache, a segunda chamada não tentaria o provider.
    assert broken.calls == 2
    assert second.degraded is True


async def test_real_answer_is_cached_and_marked_as_cached():
    class _OkProvider:
        name = "ok"
        model = "openai/gpt-4o-mini"

        def __init__(self) -> None:
            self.calls = 0

        async def decide(self, context: DecisionContext):  # noqa: ANN001
            self.calls += 1
            from aesa_agent.providers.base import LLMReply, Usage
            from aesa_core.schemas import AgentDecision

            return LLMReply(
                decision=AgentDecision(intent="account_locked", rationale="ok"),
                usage=Usage(prompt_tokens=10, completion_tokens=5, simulated=False),
            )

    settings = Settings(
        env="test",
        llm_mode="openai",
        llm_base_url="http://mock/v1",
        llm_allowed_models="openai/gpt-4o-mini",
        llm_cache_ttl_seconds=600,
    )
    router = LLMRouter(settings)
    provider = _OkProvider()
    router._providers = [provider]  # type: ignore[list-item]

    context = DecisionContext(stage="classify", user_message="conta bloqueada", role="employee")
    await router.decide(context)
    second = await router.decide(context)
    assert provider.calls == 1
    assert second.reply.usage.cached is True
    assert second.degraded is False
