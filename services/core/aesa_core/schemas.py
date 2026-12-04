from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class RiskLevel(StrEnum):
    read = "read"
    low = "low"
    high = "high"
    forbidden = "forbidden"


class RunStatus(StrEnum):
    queued = "queued"
    running = "running"
    awaiting_approval = "awaiting_approval"
    awaiting_human = "awaiting_human"
    awaiting_user = "awaiting_user"
    completed = "completed"
    escalated = "escalated"
    failed = "failed"
    blocked = "blocked"


class Intent(StrEnum):
    vpn_access = "vpn_access"
    account_locked = "account_locked"
    app_down = "app_down"
    disk_full = "disk_full"
    security_violation = "security_violation"
    general_question = "general_question"
    unknown = "unknown"


class Severity(StrEnum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=200)


class TokenOut(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - scheme name, not a secret
    expires_in: int
    user: MeOut


class MeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: str
    tenant_id: str
    email: str
    full_name: str
    role: str
    locale: str
    permissions: list[str] = Field(default_factory=list)


class SessionIn(BaseModel):
    title: str | None = Field(default=None, max_length=160)
    scenario: str | None = None


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    status: str
    scenario: str | None
    user_id: str
    created_at: datetime
    updated_at: datetime


FaultMode = Literal["provider", "tool", "timeout", "validation"]


class MessageIn(BaseModel):
    content: str = Field(min_length=1, max_length=8000)
    scenario: str | None = None
    fault: FaultMode | None = None


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    role: str
    content: str
    run_id: str | None
    created_at: datetime
    meta: dict[str, Any] = Field(default_factory=dict)


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    node: str
    agent: str
    status: str
    summary: str
    latency_ms: int
    detail: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime
    created_at: datetime


class ToolCallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tool: str
    args: dict[str, Any]
    status: str
    risk: str
    approval_id: str | None
    result: dict[str, Any] | None
    error: str | None
    blocked_reason: str | None
    started_at: datetime
    finished_at: datetime | None


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    session_id: str
    status: str
    current_node: str
    scenario: str | None
    iterations: int
    trace_id: str | None
    error: str | None
    started_at: datetime
    finished_at: datetime | None
    state: dict[str, Any] = Field(default_factory=dict)


class ChatAccepted(BaseModel):
    run_id: str
    session_id: str
    message_id: str
    status: str


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    run_id: str
    session_id: str
    tool: str
    args: dict[str, Any]
    risk: str
    reason: str
    status: str
    requested_by: str
    decided_by: str | None
    decision_note: str | None
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None


class ApprovalDecisionIn(BaseModel):
    decision: Literal["approved", "rejected"]
    note: str | None = Field(default=None, max_length=500)


class IncidentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    ref: str
    subject: str
    description: str
    severity: str
    status: str
    session_id: str | None
    assignee: str | None
    sla_due_at: datetime | None
    resolution: str | None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    trace_id: str | None = None
    created_at: datetime
    updated_at: datetime


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    actor_id: str | None
    actor_role: str
    action: str
    resource: str
    decision: str
    payload: dict[str, Any]
    prev_hash: str
    entry_hash: str
    created_at: datetime


class ToolSpecOut(BaseModel):
    name: str
    description: str
    risk: RiskLevel
    requires_approval: bool
    allowed_roles: list[str]
    parameters: dict[str, str]


class PolicyRuleOut(BaseModel):
    id: str
    title: str
    description: str
    severity: str
    enforcement: str


class AgentDecision(BaseModel):
    """Structured output produced by the LLM layer (or the simulated provider)."""

    intent: Intent = Intent.unknown
    severity: Severity = Severity.P3
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    rationale: str = ""
    needs_approval: bool = False
    action_tool: str | None = None
    action_args: dict[str, Any] = Field(default_factory=dict)
    resolution_message: str | None = None
    evidence_needed: list[str] = Field(default_factory=list)
    # True when the agent needs information only the requester can provide.
    needs_user_input: bool = False


class WorkflowStateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: str
    current_node: str
    intent: str | None = None
    severity: str | None = None
    policy_decision: str | None = None
    resolution: str | None = None
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    pending_approval_id: str | None = None


class UsageBucket(BaseModel):
    key: str
    requests: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0


class FinOpsSummary(BaseModel):
    period_days: int
    total_requests: int
    total_cost_usd: float
    simulated_requests: int
    real_requests: int
    avg_cost_per_session_usd: float
    avg_latency_ms: float
    cache_hit_rate: float
    budget_user_usd_month: float
    budget_tenant_usd_month: float
    tenant_spend_usd_month: float
    by_model: list[UsageBucket]
    by_stage: list[UsageBucket] = Field(default_factory=list)
    tool_cost: list[dict[str, Any]] = Field(default_factory=list)
    cost_per_resolved_incident_usd: float = 0.0
    avg_agent_iterations: float = 0.0
    soft_alert: bool = False
    token_quota: int = 0
    projected: dict[str, float] = Field(default_factory=dict)
    assumptions: dict[str, float] = Field(default_factory=dict)


class DashboardSummary(BaseModel):
    window_hours: int
    sessions_total: int
    sessions_active: int
    runs_total: int
    runs_completed: int
    runs_escalated: int
    runs_failed: int
    autonomous_resolution_rate: float
    escalation_rate: float
    tool_success_rate: float
    policy_blocks: int
    approvals_pending: int
    incidents_open: int
    p50_latency_ms: int
    p95_latency_ms: int
    p99_latency_ms: int
    ttft_ms_p50: int
    tokens_total: int
    cost_usd_total: float
    data_source: str
    by_scenario: dict[str, int] = Field(default_factory=dict)
    by_severity: dict[str, int] = Field(default_factory=dict)
    timeseries: list[dict[str, Any]] = Field(default_factory=list)


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


TokenOut.model_rebuild()
