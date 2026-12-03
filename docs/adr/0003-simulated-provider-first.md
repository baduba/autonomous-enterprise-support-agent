# ADR 0003 — Simulated provider first, real providers behind the same interface

- Status: accepted
- Date: 2025-01-10

## Context
A demo must be reproducible, free to run and usable by an interviewer without API keys.
Publishing numbers produced by a vendor-dependent model would also be misleading.

## Decision
`LLMProvider` is an interface with three implementations:
1. `SimulatedProvider` — deterministic, keyword-driven, clearly labelled everywhere.
2. `LiteLLMProvider` — real models, opt-in via `AESA_LLM_MODE=litellm` and a budget guard.
3. `CliChatProvider` — bridges an already-authenticated vendor CLI (no API key), with an
   argv allowlist and no shell interpretation.

## Consequences
- Tests and benchmarks measure the platform, not a vendor.
- The UI always shows which mode produced a result; `llm_usage.simulated` is stored.
- The simulated provider does not reason: quality on open-ended language is not representative.
