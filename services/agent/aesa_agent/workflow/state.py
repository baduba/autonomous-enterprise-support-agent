from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    run_id: str
    tenant_id: str
    tenant_slug: str
    session_id: str
    user_id: str
    role: str
    email: str
    locale: str
    user_message: str
    scenario: str | None
    fault_mode: str | None
    history: list[dict[str, str]]

    intent: str
    severity: str
    confidence: float
    rationale: str
    injection: dict[str, Any]

    evidence: list[dict[str, Any]]
    evidence_sufficient: bool
    observations: list[dict[str, Any]]
    notes: list[str]
    degraded: bool
    provider_chain: list[str]

    action_tool: str | None
    action_args: dict[str, Any]
    policy: dict[str, Any]
    policy_decision: str | None
    approval_id: str | None
    approval_status: str | None

    # Committed before the mutation so a crash between the tool call and the
    # confirmation write replays the same action (same idempotency key).
    execution_intent: dict[str, Any]
    execution: dict[str, Any] | None
    verification: dict[str, Any] | None
    attempts: int

    resolution: str
    outcome: str
    incident_ref: str | None
    blocked: bool
    errors: list[str]
    faulted: bool
    trace_id: str
    status: str
    iterations: int


NODE_SEQUENCE = [
    "authenticate",
    "classify_intent",
    "assess_severity",
    "retrieve_knowledge",
    "investigate",
    "select_action",
    "evaluate_policy",
    "request_approval",
    "execute_tool",
    "verify_outcome",
    "resolve_or_escalate",
    "audit_and_report",
]
