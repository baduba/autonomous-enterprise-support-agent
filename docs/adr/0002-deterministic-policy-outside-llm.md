# ADR 0002 — Policy is deterministic and lives outside the LLM

- Status: accepted
- Date: 2025-01-10

## Context
An LLM can be manipulated by content in tickets, logs or documents. Any design where the
model decides whether an action is allowed fails under prompt injection.

## Decision
Every state-changing tool call is evaluated by `PolicyEngine` (pure Python, ordered rules
R-001..R-014). The LLM only proposes an action; the engine decides. Objects that reach the
engine come from Pydantic-validated arguments.

## Consequences
- Prompt injection cannot grant a capability: the rule set is data-independent of the model.
- New tools must declare a `ToolSpec` (risk, roles, parameters) or they are denied (R-002).
- Rules must be maintained deliberately; each change is an audit-visible event.
- Trade-off: less flexible than "model judgement" for ambiguous cases, which is the point.
