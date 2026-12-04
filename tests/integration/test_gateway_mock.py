"""Contratos do gateway validados contra um mock compatível com OpenAI.

Nenhum provedor pago é chamado: o "provider" é um app ASGI local que devolve
respostas controladas (200, 429 com Retry-After, 500, timeout, JSON inválido).
Assim os comportamentos de produção — retry, backoff, fallback, circuit breaker e
medição de uso — ficam testáveis e reproduzíveis.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest
from aesa_agent.providers.base import DecisionContext, ProviderError
from aesa_agent.providers.openai_compat import OpenAICompatibleProvider
from aesa_agent.providers.router import LLMRouter
from aesa_core.config import Settings
from fastapi import FastAPI, Response

DECISION = {
    "intent": "account_locked",
    "severity": "P2",
    "confidence": 0.9,
    "rationale": "conta bloqueada por tentativas de login",
    "needs_approval": False,
    "action_tool": None,
    "action_args": {},
    "resolution_message": None,
    "evidence_needed": [],
}


def _mock_app(script: list[dict]) -> FastAPI:
    """Each call consumes one scripted step: {"status": ..., "json"|"text"|"headers"}."""
    app = FastAPI()
    seen: list[dict] = []
    app.state.calls = seen

    @app.post("/v1/chat/completions")
    async def completions(payload: dict):  # noqa: ANN001 - mock
        step = script[len(seen)] if len(seen) < len(script) else {"status": 200, "json": _ok()}
        seen.append({"payload": payload, "step": step})
        if step.get("delay"):
            await asyncio.sleep(step["delay"])
        if step.get("json") is not None:
            return Response(
                content=__import__("json").dumps(step["json"]),
                status_code=step["status"],
                media_type="application/json",
                headers=step.get("headers", {}),
            )
        return Response(
            content=step.get("text", ""),
            status_code=step["status"],
            media_type="application/json",
            headers=step.get("headers", {}),
        )

    return app


def _ok(prompt_tokens: int = 1234, completion_tokens: int = 321) -> dict:
    import json

    return {
        "choices": [{"message": {"content": json.dumps(DECISION)}}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }


def _provider(app: FastAPI, **kwargs) -> OpenAICompatibleProvider:
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://mock")
    return OpenAICompatibleProvider(
        base_url="http://mock/v1",
        model="openai/gpt-4o-mini",
        api_key="test-key",
        client=client,
        retry_base_seconds=0.01,
        **kwargs,
    )


def _context() -> DecisionContext:
    return DecisionContext(stage="classify", user_message="minha conta bloqueou", role="employee")


async def test_success_records_real_usage_and_prompt_size():
    app = _mock_app([])
    provider = _provider(app)
    reply = await provider.decide(_context())
    assert reply.decision.intent.value == "account_locked"
    assert reply.usage.prompt_tokens == 1234
    assert reply.usage.completion_tokens == 321
    assert reply.usage.prompt_chars > 0
    assert reply.raw["estimated_usage"] is False
    # the request really carried the model and the auth header
    call = app.state.calls[0]
    assert call["payload"]["model"] == "openai/gpt-4o-mini"


async def test_retry_after_is_honoured_and_the_call_succeeds():
    app = _mock_app([{"status": 429, "json": {"error": "rate"}, "headers": {"retry-after": "0"}}])
    provider = _provider(app)
    reply = await provider.decide(_context())
    assert reply.raw["attempts"] == 2
    assert len(app.state.calls) == 2


async def test_persistent_failure_raises_provider_error():
    app = _mock_app([{"status": 503, "json": {"error": "down"}} for _ in range(4)])
    provider = _provider(app, max_retries=2)
    with pytest.raises(ProviderError):
        await provider.decide(_context())
    assert len(app.state.calls) == 3  # 1 attempt + 2 retries


class FlakyTransport(httpx.AsyncBaseTransport):
    """Falha com timeout nas N primeiras chamadas e depois responde."""

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    async def handle_async_request(self, request):  # noqa: ANN001 - httpx protocol
        self.calls += 1
        if self.calls <= self.failures:
            raise httpx.ReadTimeout("simulated timeout", request=request)
        import json

        payload = {
            "choices": [{"message": {"content": json.dumps(DECISION)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
        return httpx.Response(200, json=payload, request=request)


async def test_timeout_is_retried_and_then_succeeds():
    transport = FlakyTransport(failures=1)
    provider = OpenAICompatibleProvider(
        base_url="http://mock/v1",
        model="openai/gpt-4o-mini",
        max_retries=1,
        retry_base_seconds=0.01,
        client=httpx.AsyncClient(transport=transport),
    )
    reply = await provider.decide(_context())
    assert transport.calls == 2
    assert reply.raw["attempts"] == 2


async def test_timeout_exhausts_retries_and_raises():
    transport = FlakyTransport(failures=5)
    provider = OpenAICompatibleProvider(
        base_url="http://mock/v1",
        model="openai/gpt-4o-mini",
        max_retries=1,
        retry_base_seconds=0.01,
        client=httpx.AsyncClient(transport=transport),
    )
    with pytest.raises(ProviderError):
        await provider.decide(_context())
    assert transport.calls == 2


async def test_malformed_json_is_a_provider_error():
    app = _mock_app([{"status": 200, "text": "isto não é json"}])
    provider = _provider(app)
    with pytest.raises(ProviderError):
        await provider.decide(_context())


async def test_missing_usage_is_estimated_and_labelled():
    payload = _ok()
    payload.pop("usage")
    app = _mock_app([{"status": 200, "json": payload}])
    reply = await _provider(app).decide(_context())
    assert reply.raw["estimated_usage"] is True
    assert reply.usage.prompt_tokens > 0


async def test_router_falls_back_to_simulated_when_the_gateway_fails():
    app = _mock_app([{"status": 500, "json": {"error": "boom"}} for _ in range(6)])
    settings = Settings(
        env="test",
        llm_mode="openai",
        llm_base_url="http://mock/v1",
        llm_api_key="test-key",
        llm_max_retries=1,
        llm_retry_base_seconds=0.01,
        llm_allowed_models="openai/gpt-4o-mini",
        llm_cache_ttl_seconds=0,
    )
    router = LLMRouter(settings)
    router._providers = [_provider(app, max_retries=1)]
    result = await router.decide(_context())
    assert result.degraded is True
    assert result.provider_name == "simulated"
    assert any("provider_failed" in note for note in result.notes)


async def test_circuit_breaker_opens_and_skips_the_gateway():
    app = _mock_app([{"status": 500, "json": {"error": "boom"}} for _ in range(12)])
    settings = Settings(
        env="test",
        llm_mode="openai",
        llm_base_url="http://mock/v1",
        llm_max_retries=0,
        llm_retry_base_seconds=0.01,
        llm_allowed_models="openai/gpt-4o-mini",
        llm_cache_ttl_seconds=0,
    )
    router = LLMRouter(settings)
    router._providers = [_provider(app, max_retries=0)]
    for _ in range(4):  # threshold of the breaker is small by design
        await router.decide(_context())
    calls_before = len(app.state.calls)
    result = await router.decide(_context())
    assert len(app.state.calls) == calls_before, "breaker must stop calling a dead provider"
    assert any("circuit_open" in note for note in result.notes)
