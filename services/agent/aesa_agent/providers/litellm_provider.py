from __future__ import annotations

import json
import re
import time
from typing import Any

from aesa_core.finops import compute_cost
from aesa_core.schemas import AgentDecision

from ..prompts import build_messages
from .base import DecisionContext, LLMReply, ProviderError, Usage


def strip_code_fence(raw: str) -> str:
    text = raw.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.DOTALL)
    if fence:
        return fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        return text[start : end + 1]
    return text


def parse_decision(raw: str) -> AgentDecision:
    try:
        payload: Any = json.loads(strip_code_fence(raw))
    except json.JSONDecodeError as exc:
        raise ProviderError(f"provider returned non-JSON output: {exc}") from exc
    if not isinstance(payload, dict):
        raise ProviderError("provider returned a non-object JSON value")
    try:
        return AgentDecision.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - pydantic ValidationError
        raise ProviderError(f"provider output failed schema validation: {exc}") from exc


class LiteLLMProvider:
    """Real provider adapter. Requires the optional ``llm`` extra and API keys."""

    name = "litellm"

    def __init__(self, model: str, *, timeout: float = 45.0, max_tokens: int = 800):
        self.model = model
        self.timeout = timeout
        self.max_tokens = max_tokens

    async def decide(self, context: DecisionContext) -> LLMReply:
        try:
            import litellm
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ProviderError("litellm extra is not installed") from exc

        started = time.perf_counter()
        messages = build_messages(context)
        try:
            response = await litellm.acompletion(
                model=self.model,
                messages=messages,
                temperature=0.1,
                max_tokens=self.max_tokens,
                timeout=self.timeout,
                response_format={"type": "json_object"},
            )
        except Exception as exc:  # noqa: BLE001 - any provider failure triggers fallback
            raise ProviderError(f"litellm call failed: {exc}") from exc

        content = response["choices"][0]["message"]["content"] or ""
        decision = parse_decision(content)
        usage_obj = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage_obj, "completion_tokens", 0) or 0)
        latency_ms = int((time.perf_counter() - started) * 1000)
        return LLMReply(
            decision=decision,
            usage=Usage(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=compute_cost(self.model, prompt_tokens, completion_tokens),
                latency_ms=latency_ms,
                model=self.model,
                provider=self.name,
                simulated=False,
                prompt_chars=sum(len(str(m.get("content", ""))) for m in messages),
            ),
            raw={"model": self.model},
        )
