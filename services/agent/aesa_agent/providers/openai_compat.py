"""Provider HTTP compatível com a API de chat da OpenAI.

Por que existe: o modo CLI não permite medir custo (o console injeta contexto
próprio e o `usage` varia até 6x para o mesmo prompt) e o modo LiteLLM exige a
dependência opcional. Este adaptador fala HTTP puro com qualquer endpoint
`/v1/chat/completions`, o que cobre OpenAI, Azure OpenAI (com `api-key`), Gemini no
modo compatível, vLLM/Ollama e **um mock local usado nos testes**.

Aqui ficam as garantias que o gateway precisa ter e que são testáveis sem provedor
pago:

- timeout explícito por chamada;
- retry apenas em 429/5xx/timeout, com backoff exponencial e jitter;
- respeito ao `Retry-After`;
- erro de parse vira `ProviderError` (para o router acionar fallback);
- `usage` real da resposta, com estimativa **identificada** quando ausente.
"""

from __future__ import annotations

import asyncio
import random  # noqa: S311 - jitter only, never used for security
import time
from typing import Any

import httpx
from aesa_core.finops import compute_cost

from ..prompts import build_messages
from ..sanitize import estimate_tokens
from .base import DecisionContext, LLMReply, ProviderError, Usage
from .litellm_provider import parse_decision

RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


class OpenAICompatibleProvider:
    name = "openai_compat"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        auth_header: str = "Authorization",
        auth_prefix: str = "Bearer ",
        timeout: float = 30.0,
        max_tokens: int = 800,
        max_retries: int = 2,
        retry_base_seconds: float = 0.5,
        client: httpx.AsyncClient | None = None,
    ):
        if not base_url:
            raise ProviderError("openai_compat requires a base_url")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.auth_header = auth_header
        self.auth_prefix = auth_prefix
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.max_retries = max_retries
        self.retry_base_seconds = retry_base_seconds
        self._client = client

    # ---------------------------------------------------------------- internals
    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers[self.auth_header] = f"{self.auth_prefix}{self.api_key}"
        return headers

    def _payload(self, context: DecisionContext) -> dict[str, Any]:
        return {
            "model": self.model,
            "messages": build_messages(context),
            "temperature": 0.1,
            "max_tokens": self.max_tokens,
            "response_format": {"type": "json_object"},
        }

    @staticmethod
    def _retry_after(response: httpx.Response, attempt: int, base: float) -> float:
        header = response.headers.get("retry-after")
        if header:
            try:
                return float(header)
            except ValueError:
                pass
        # exponential backoff with jitter, capped so a bad provider cannot pin a run
        return min(8.0, base * (2**attempt)) * (0.5 + random.random() / 2)  # noqa: S311

    async def decide(self, context: DecisionContext) -> LLMReply:
        started = time.perf_counter()
        client = self._client or httpx.AsyncClient(timeout=self.timeout)
        owns_client = self._client is None
        last_error = "unknown"
        try:
            for attempt in range(self.max_retries + 1):
                try:
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        json=self._payload(context),
                        headers=self._headers(),
                        # Enforce the provider timeout per request: a caller-supplied
                        # client may carry a longer default.
                        timeout=self.timeout,
                    )
                except httpx.TimeoutException as exc:
                    last_error = f"timeout after {self.timeout}s"
                    if attempt >= self.max_retries:
                        raise ProviderError(last_error) from exc
                    await asyncio.sleep(self.retry_base_seconds * (2**attempt))
                    continue
                except httpx.HTTPError as exc:  # connection reset, DNS, TLS...
                    raise ProviderError(f"transport error: {exc}") from exc

                if response.status_code in RETRYABLE_STATUS:
                    last_error = f"http {response.status_code}"
                    if attempt >= self.max_retries:
                        raise ProviderError(f"{last_error} after {attempt + 1} attempts")
                    await asyncio.sleep(
                        self._retry_after(response, attempt, self.retry_base_seconds)
                    )
                    continue
                if response.status_code >= 400:
                    raise ProviderError(f"http {response.status_code}: {response.text[:200]}")

                try:
                    body = response.json()
                    content = body["choices"][0]["message"]["content"] or ""
                except Exception as exc:  # noqa: BLE001 - malformed payload
                    raise ProviderError(f"malformed provider response: {exc}") from exc

                decision = parse_decision(content)
                raw_usage = body.get("usage") or {}
                prompt_tokens = int(raw_usage.get("prompt_tokens") or 0)
                completion_tokens = int(raw_usage.get("completion_tokens") or 0)
                estimated = not (prompt_tokens or completion_tokens)
                prompt_text = "".join(str(m.get("content", "")) for m in build_messages(context))
                if not prompt_tokens:
                    prompt_tokens = estimate_tokens(prompt_text)
                if not completion_tokens:
                    completion_tokens = estimate_tokens(content)
                return LLMReply(
                    decision=decision,
                    usage=Usage(
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        cost_usd=compute_cost(self.model, prompt_tokens, completion_tokens),
                        latency_ms=int((time.perf_counter() - started) * 1000),
                        model=self.model,
                        provider=self.name,
                        simulated=False,
                        prompt_chars=len(prompt_text),
                    ),
                    raw={"estimated_usage": estimated, "attempts": attempt + 1},
                )
            raise ProviderError(last_error)  # pragma: no cover - loop always returns/raises
        finally:
            if owns_client:
                await client.aclose()
