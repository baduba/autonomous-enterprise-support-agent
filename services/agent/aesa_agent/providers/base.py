from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from aesa_core.schemas import AgentDecision, Severity

Stage = Literal["classify", "investigate", "plan", "compose"]


class ProviderError(RuntimeError):
    """Raised when a provider fails in a way that should trigger fallback."""


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    model: str = "simulated/deterministic"
    provider: str = "simulated"
    simulated: bool = True
    cached: bool = False
    # Size of the prompt we actually sent. Token audits need the input *shape*,
    # not only the billed total: a huge system prompt and a huge data payload have
    # completely different fixes.
    prompt_chars: int = 0


@dataclass
class LLMReply:
    decision: AgentDecision
    usage: Usage
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class DecisionContext:
    stage: Stage
    user_message: str
    role: str
    intent_hint: str | None = None
    severity_hint: str | None = None
    evidence: list[dict[str, Any]] = field(default_factory=list)
    observations: list[dict[str, Any]] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    # name -> {description, risk, parameters, required}; lets a real model fill
    # arguments instead of inventing field names.
    tool_schemas: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Extra instructions for this specific call (e.g. "your args were rejected").
    locale_notes: list[str] = field(default_factory=list)
    policy_notes: list[str] = field(default_factory=list)
    history: list[dict[str, str]] = field(default_factory=list)
    locale: str = "pt-BR"
    # Necessário para isolar injeção de falhas e cache por tenant.
    tenant_id: str = ""
    # Kill switch: False reproduces the pre-optimization prompt exactly.
    optimise: bool = True


class LLMProvider(Protocol):
    name: str

    async def decide(self, context: DecisionContext) -> LLMReply: ...


SEVERITY_ORDER = {Severity.P1: 1, Severity.P2: 2, Severity.P3: 3, Severity.P4: 4}


def percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((pct / 100) * (len(ordered) - 1)))))
    return ordered[index]


def stopwatch() -> float:
    return time.perf_counter()
