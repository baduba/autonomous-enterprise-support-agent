"""Provider package.

Re-exports are resolved lazily: `prompts.py` depends on `providers.base`, so eager
imports here created a cycle (`prompts` -> `providers` -> `cli_chat` -> `prompts`)
that surfaced whenever a caller imported `aesa_agent.prompts` first.
"""

from __future__ import annotations

from typing import Any

from .base import DecisionContext, LLMProvider, LLMReply, ProviderError, Usage

_LAZY = {
    "CliChatProvider": ".cli_chat",
    "SimulatedProvider": ".simulated",
    "LLMRouter": ".router",
}

__all__ = [
    "CliChatProvider",
    "DecisionContext",
    "LLMProvider",
    "LLMReply",
    "LLMRouter",
    "ProviderError",
    "SimulatedProvider",
    "Usage",
]


def __getattr__(name: str) -> Any:
    module = _LAZY.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    resolved = import_module(module, __name__)
    return getattr(resolved, name)
