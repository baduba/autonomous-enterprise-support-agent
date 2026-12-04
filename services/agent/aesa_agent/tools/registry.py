from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from aesa_core.models import Incident
from aesa_core.schemas import Severity
from aesa_core.security import permissions_for
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from ..policy.registry import TOOL_SPECS, ToolSpec
from .client import SandboxError
from .models import ToolContext, ToolResult


def _idempotency_key(ctx: ToolContext, tool: str, args: dict[str, Any]) -> str:
    payload = json.dumps({"run": ctx.run_id, "tool": tool, "args": args}, sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:48]


def _email_username(email: str) -> str:
    return email.split("@")[0]


class EmailArg(BaseModel):
    email: str = Field(pattern=r"^[\w.+-]+@[\w-]+\.[\w.]+$", max_length=254)


class AccountArg(BaseModel):
    username: str = Field(min_length=1, max_length=80)


class UnlockArgs(EmailArg):
    reason: str = Field(min_length=3, max_length=300)


class ServiceArg(BaseModel):
    service: str = Field(min_length=1, max_length=80)


class LogsArgs(ServiceArg):
    level: str | None = None
    limit: int = Field(default=50, ge=1, le=200)


class MetricsArgs(ServiceArg):
    minutes: int = Field(default=30, ge=5, le=1440)


class SearchArgs(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    top_k: int = Field(default=5, ge=1, le=10)


class DiskArgs(BaseModel):
    host: str = Field(min_length=1, max_length=80)


class CleanupArgs(DiskArgs):
    path: str = Field(min_length=1, max_length=200)
    categories: list[str] = Field(min_length=1, max_length=10)
    reason: str = Field(min_length=3, max_length=300)


class RestartArgs(ServiceArg):
    reason: str = Field(min_length=3, max_length=300)


class IncidentCreateArgs(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=4000)
    severity: str = Field(default="P3", pattern="^P[1-4]$")
    requester_email: str | None = None


class IncidentUpdateArgs(BaseModel):
    ref: str = Field(min_length=3, max_length=30)
    status: str | None = Field(default=None, pattern="^(open|in_progress|resolved|escalated)$")
    assignee: str | None = Field(default=None, max_length=120)
    note: str | None = Field(default=None, max_length=2000)


class IncidentResolveArgs(BaseModel):
    ref: str = Field(min_length=3, max_length=30)
    resolution: str = Field(min_length=3, max_length=2000)


class IncidentEscalateArgs(BaseModel):
    ref: str | None = Field(default=None, max_length=30)
    reason: str = Field(min_length=3, max_length=1000)
    severity: str | None = Field(default=None, pattern="^P[1-4]$")
    assignee: str = Field(default="tier2-oncall", max_length=120)


class ApprovalArgs(BaseModel):
    tool: str = Field(min_length=1, max_length=60)
    reason: str = Field(min_length=3, max_length=300)


class VerifyArgs(BaseModel):
    tool: str = Field(min_length=1, max_length=60)


SLA_HOURS = {Severity.P1: 4, Severity.P2: 8, Severity.P3: 24, Severity.P4: 72}


async def _sync_incident(ctx: ToolContext, ref: str) -> Incident | None:
    return (
        await ctx.db.execute(
            select(Incident).where(Incident.tenant_id == ctx.tenant_id, Incident.ref == ref)
        )
    ).scalar_one_or_none()


# --------------------------------------------------------------------------- handlers
async def get_user_identity(ctx: ToolContext, args: dict) -> ToolResult:
    payload = EmailArg.model_validate(args)
    data = await ctx.sandbox.get(f"/v1/identity/users/{payload.email}")
    return ToolResult(
        ok=True,
        data=data,
        summary=f"identity resolved for {payload.email} ({data['user']['department']})",
        evidence=[
            {
                "kind": "identity",
                "email": payload.email,
                "status": data["accounts"][0]["status"] if data["accounts"] else "unknown",
            }
        ],
    )


async def get_account_status(ctx: ToolContext, args: dict) -> ToolResult:
    payload = AccountArg.model_validate(args)
    data = await ctx.sandbox.get(f"/v1/identity/accounts/{payload.username}")
    return ToolResult(
        ok=True,
        data=data,
        summary=f"account {payload.username} is {data['status']} "
        f"(failed_attempts={data['failed_attempts']})",
        evidence=[{"kind": "account", "username": payload.username, "status": data["status"]}],
    )


async def unlock_account(ctx: ToolContext, args: dict) -> ToolResult:
    payload = UnlockArgs.model_validate(args)
    before = await ctx.sandbox.get(f"/v1/identity/accounts/{_email_username(payload.email)}")
    data = await ctx.sandbox.post(
        f"/v1/identity/accounts/{_email_username(payload.email)}/unlock",
        {"reason": payload.reason, "requested_by": ctx.email},
        idempotency_key=_idempotency_key(ctx, "unlock_account", payload.model_dump()),
    )
    changed = bool(data.get("changed"))
    summary = (
        f"account {payload.email} unlocked (was {before['status']}, now {data['status']})"
        if changed
        else f"account {payload.email} was already {data['status']}; no change required"
    )
    return ToolResult(
        ok=True,
        data=data,
        mutated=changed,
        before={"status": before["status"]},
        after={"status": data["status"]},
        summary=summary,
        evidence=[
            {
                "kind": "action",
                "action": "unlock_account",
                "target": payload.email,
                "before": before["status"],
                "after": data["status"],
            }
        ],
    )


async def get_service_status(ctx: ToolContext, args: dict) -> ToolResult:
    payload = ServiceArg.model_validate(args)
    data = await ctx.sandbox.get(f"/v1/monitoring/services/{payload.service}")
    deps = ", ".join(f"{d['name']}={d['status']}" for d in data.get("dependencies", [])) or "none"
    return ToolResult(
        ok=True,
        data=data,
        summary=f"{payload.service} is {data['status']}; dependencies: {deps}",
        evidence=[
            {
                "kind": "service",
                "service": payload.service,
                "status": data["status"],
                "dependencies": data.get("dependencies", []),
            }
        ],
    )


async def query_application_logs(ctx: ToolContext, args: dict) -> ToolResult:
    payload = LogsArgs.model_validate(args)
    data = await ctx.sandbox.get(
        "/v1/monitoring/logs", service=payload.service, level=payload.level, limit=payload.limit
    )
    top = data["logs"][:3]
    return ToolResult(
        ok=True,
        data=data,
        summary=f"{data['count']} log lines for {payload.service}; first error: "
        f"{(top[0]['message'][:120] if top else 'none')}",
        evidence=[{"kind": "logs", "service": payload.service, "sample": top}],
    )


async def query_infrastructure_metrics(ctx: ToolContext, args: dict) -> ToolResult:
    payload = MetricsArgs.model_validate(args)
    data = await ctx.sandbox.get(
        f"/v1/monitoring/services/{payload.service}/metrics", minutes=payload.minutes
    )
    latest = data.get("latest", {})
    summary = ", ".join(f"{key}={value}" for key, value in sorted(latest.items()))
    return ToolResult(
        ok=True,
        data=data,
        summary=f"metrics for {payload.service}: {summary or 'no data'}",
        evidence=[{"kind": "metrics", "service": payload.service, "latest": latest}],
    )


async def search_knowledge_base(ctx: ToolContext, args: dict) -> ToolResult:
    payload = SearchArgs.model_validate(args)
    hits = await ctx.search_index.search(
        ctx.db, tenant_id=ctx.tenant_id, roles=[ctx.role], query=payload.query, k=payload.top_k
    )
    evidence = [hit.to_evidence() for hit in hits]
    if not hits:
        return ToolResult(
            ok=True,
            data={"hits": [], "sufficient": False},
            summary="no knowledge base evidence found",
            evidence=[],
        )
    return ToolResult(
        ok=True,
        data={"hits": evidence, "sufficient": hits[0].score >= 0.25},
        summary=f"{len(hits)} knowledge chunks retrieved; top={hits[0].doc_key} "
        f"(score={hits[0].score:.3f})",
        evidence=evidence,
    )


async def get_disk_usage(ctx: ToolContext, args: dict) -> ToolResult:
    payload = DiskArgs.model_validate(args)
    data = await ctx.sandbox.get(f"/v1/infra/hosts/{payload.host}/disk")
    volume = data["volumes"][0]
    eligible = [c for c in volume["cleanup_candidates"] if c.get("eligible")]
    return ToolResult(
        ok=True,
        data=data,
        summary=f"{payload.host}{volume['path']} at {volume['used_pct']}% "
        f"({len(eligible)} eligible cleanup categories)",
        evidence=[
            {
                "kind": "disk",
                "host": payload.host,
                "path": volume["path"],
                "used_pct": volume["used_pct"],
                "candidates": volume["cleanup_candidates"],
            }
        ],
    )


async def cleanup_sandbox_disk(ctx: ToolContext, args: dict) -> ToolResult:
    payload = CleanupArgs.model_validate(args)
    before = await ctx.sandbox.get(f"/v1/infra/hosts/{payload.host}/disk")
    volume = before["volumes"][0]
    data = await ctx.sandbox.post(
        f"/v1/infra/hosts/{payload.host}/cleanup",
        {"path": payload.path, "categories": payload.categories, "reason": payload.reason},
        idempotency_key=_idempotency_key(ctx, "cleanup_sandbox_disk", payload.model_dump()),
    )
    return ToolResult(
        ok=True,
        data=data,
        mutated=True,
        before={"used_pct": volume["used_pct"]},
        after={"used_pct": data["used_pct_after"]},
        summary=f"freed {data['freed_gb']} GB on {payload.host}{payload.path}; "
        f"usage {volume['used_pct']}% -> {data['used_pct_after']}%",
        evidence=[
            {
                "kind": "action",
                "action": "cleanup_sandbox_disk",
                "host": payload.host,
                "freed_gb": data["freed_gb"],
                "used_pct_after": data["used_pct_after"],
            }
        ],
    )


async def restart_sandbox_service(ctx: ToolContext, args: dict) -> ToolResult:
    payload = RestartArgs.model_validate(args)
    before = await ctx.sandbox.get(f"/v1/monitoring/services/{payload.service}")
    data = await ctx.sandbox.post(
        f"/v1/infra/services/{payload.service}/restart",
        {"reason": payload.reason},
        idempotency_key=_idempotency_key(ctx, "restart_sandbox_service", payload.model_dump()),
    )
    return ToolResult(
        ok=True,
        data=data,
        mutated=True,
        before={"status": before["status"], "restart_count": before["restart_count"]},
        after={"status": data["status"], "restart_count": data["restart_count"]},
        summary=f"{payload.service} restarted: {before['status']} -> {data['status']} "
        f"(restart #{data['restart_count']})",
        evidence=[
            {
                "kind": "action",
                "action": "restart_sandbox_service",
                "service": payload.service,
                "before": before["status"],
                "after": data["status"],
            }
        ],
    )


async def create_incident(ctx: ToolContext, args: dict) -> ToolResult:
    payload = IncidentCreateArgs.model_validate(args)
    ticket = await ctx.sandbox.post(
        "/v1/desk/tickets",
        {
            "subject": payload.subject,
            "description": payload.description,
            "requester_email": payload.requester_email or ctx.email,
            "severity": payload.severity,
        },
    )
    hours = SLA_HOURS.get(Severity(payload.severity), 24)
    incident = Incident(
        tenant_id=ctx.tenant_id,
        ref=ticket["ref"],
        subject=payload.subject,
        description=payload.description,
        severity=payload.severity,
        status="open",
        session_id=ctx.session_id,
        assignee=None,
        sla_due_at=datetime.now(UTC) + timedelta(hours=hours),
        external_id=ticket["ref"],
        trace_id=ctx.trace_id,
    )
    ctx.db.add(incident)
    await ctx.db.commit()
    return ToolResult(
        ok=True,
        data={"ref": ticket["ref"], "severity": payload.severity},
        mutated=True,
        summary=f"incident {ticket['ref']} created with severity {payload.severity}",
        evidence=[{"kind": "incident", "ref": ticket["ref"], "severity": payload.severity}],
        after={"status": "open"},
    )


async def update_incident(ctx: ToolContext, args: dict) -> ToolResult:
    payload = IncidentUpdateArgs.model_validate(args)
    patch: dict[str, Any] = {}
    if payload.status:
        patch["status"] = payload.status
    if payload.assignee:
        patch["assignee"] = payload.assignee
    if payload.note:
        patch["note"] = payload.note
    ticket = await ctx.sandbox.patch(f"/v1/desk/tickets/{payload.ref}", patch)
    incident = await _sync_incident(ctx, payload.ref)
    if incident:
        if payload.status:
            incident.status = payload.status
        if payload.assignee:
            incident.assignee = payload.assignee
        await ctx.db.commit()
    return ToolResult(
        ok=True,
        data=ticket,
        mutated=True,
        summary=f"incident {payload.ref} updated to {ticket['status']}",
        evidence=[{"kind": "incident", "ref": payload.ref, "status": ticket["status"]}],
        after={"status": ticket["status"]},
    )


async def resolve_incident(ctx: ToolContext, args: dict) -> ToolResult:
    payload = IncidentResolveArgs.model_validate(args)
    ticket = await ctx.sandbox.post(
        f"/v1/desk/tickets/{payload.ref}/resolve", {"resolution": payload.resolution}
    )
    incident = await _sync_incident(ctx, payload.ref)
    if incident:
        incident.status = "resolved"
        incident.resolution = payload.resolution
        await ctx.db.commit()
    return ToolResult(
        ok=True,
        data=ticket,
        mutated=True,
        summary=f"incident {payload.ref} resolved",
        evidence=[
            {
                "kind": "incident",
                "ref": payload.ref,
                "status": "resolved",
                "resolution": payload.resolution,
            }
        ],
        after={"status": "resolved"},
    )


async def escalate_incident(ctx: ToolContext, args: dict) -> ToolResult:
    payload = IncidentEscalateArgs.model_validate(args)
    ref = payload.ref
    # Escalation is a platform action: the agent routes the case to the human tier
    # on the requester's behalf, so it uses the service identity for the desk write
    # while the originating actor stays recorded in the local audit trail.
    desk = ctx.system_sandbox or ctx.sandbox
    if not ref:
        created = await create_incident(
            ctx,
            {
                "subject": f"Escalation: {payload.reason[:120]}",
                "description": payload.reason,
                "severity": payload.severity or "P2",
                "requester_email": ctx.email,
            },
        )
        ref = created.data.get("ref")
    await desk.post(
        f"/v1/desk/tickets/{ref}/escalate",
        {"reason": f"{payload.reason} (requested by {ctx.email})", "assignee": payload.assignee},
    )
    incident = await _sync_incident(ctx, ref) if ref else None
    if incident:
        incident.status = "escalated"
        incident.assignee = payload.assignee
        if payload.severity:
            incident.severity = payload.severity
        await ctx.db.commit()
    return ToolResult(
        ok=True,
        data={"ref": ref, "assignee": payload.assignee},
        mutated=True,
        summary=f"incident {ref} escalated to {payload.assignee}",
        evidence=[
            {"kind": "incident", "ref": ref, "status": "escalated", "reason": payload.reason}
        ],
        after={"status": "escalated"},
    )


async def request_human_approval(ctx: ToolContext, args: dict) -> ToolResult:
    payload = ApprovalArgs.model_validate(args)
    return ToolResult(
        ok=True,
        data={"tool": payload.tool, "reason": payload.reason},
        summary=f"approval requested for {payload.tool}",
        evidence=[{"kind": "approval", "tool": payload.tool}],
    )


async def verify_action_result(ctx: ToolContext, args: dict) -> ToolResult:
    payload = VerifyArgs.model_validate(args)
    from ..verification import verify_action

    verification = await verify_action(ctx, payload.tool, args.get("args", {}) or {})
    return ToolResult(
        ok=verification.passed,
        data=verification.to_dict(),
        summary=verification.summary,
        evidence=verification.evidence,
        error=None if verification.passed else "verification_failed",
    )


# One Pydantic model per tool: used to validate arguments before execution and to
# publish the real schema to the model, so it does not have to guess field names.
TOOL_ARG_MODELS: dict[str, type[BaseModel]] = {
    "get_user_identity": EmailArg,
    "get_account_status": AccountArg,
    "unlock_account": UnlockArgs,
    "get_service_status": ServiceArg,
    "query_application_logs": LogsArgs,
    "query_infrastructure_metrics": MetricsArgs,
    "search_knowledge_base": SearchArgs,
    "get_disk_usage": DiskArgs,
    "cleanup_sandbox_disk": CleanupArgs,
    "restart_sandbox_service": RestartArgs,
    "create_incident": IncidentCreateArgs,
    "update_incident": IncidentUpdateArgs,
    "resolve_incident": IncidentResolveArgs,
    "escalate_incident": IncidentEscalateArgs,
    "request_human_approval": ApprovalArgs,
    "verify_action_result": VerifyArgs,
}


_KEEP_FIELDS = (
    "type",
    "description",
    "pattern",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "enum",
)


def _compact_field(spec: dict[str, Any]) -> dict[str, Any]:
    """Strip schema noise that only the model pays for.

    Pydantic emits `title`, `default` and `anyOf: [X, null]` for optional fields.
    None of that helps the model fill the argument, and it is sent on every call.
    """
    if "anyOf" in spec:
        branches = [item for item in spec["anyOf"] if item.get("type") != "null"]
        merged = {**branches[0]} if len(branches) == 1 else {"type": "string"}
        if "description" in spec:
            merged["description"] = spec["description"]
        spec = merged
    return {key: spec[key] for key in _KEEP_FIELDS if key in spec}


def tool_schemas(names: list[str], *, compact: bool = True) -> dict[str, dict[str, Any]]:
    """JSON schemas for the tools a caller may use (fed to the model)."""
    schemas: dict[str, dict[str, Any]] = {}
    for name in names:
        model = TOOL_ARG_MODELS.get(name)
        if model is None:
            continue
        schema = model.model_json_schema()
        schemas[name] = {
            "description": TOOL_SPECS[name].description,
            "risk": TOOL_SPECS[name].risk.value,
            "parameters": {
                field: (_compact_field(spec) if compact else spec)
                for field, spec in schema.get("properties", {}).items()
            },
            "required": schema.get("required", []),
        }
    return schemas


Handler = Callable[[ToolContext, dict], Any]

HANDLERS: dict[str, Handler] = {
    "get_user_identity": get_user_identity,
    "get_account_status": get_account_status,
    "unlock_account": unlock_account,
    "get_service_status": get_service_status,
    "query_application_logs": query_application_logs,
    "query_infrastructure_metrics": query_infrastructure_metrics,
    "search_knowledge_base": search_knowledge_base,
    "get_disk_usage": get_disk_usage,
    "cleanup_sandbox_disk": cleanup_sandbox_disk,
    "restart_sandbox_service": restart_sandbox_service,
    "create_incident": create_incident,
    "update_incident": update_incident,
    "resolve_incident": resolve_incident,
    "escalate_incident": escalate_incident,
    "request_human_approval": request_human_approval,
    "verify_action_result": verify_action_result,
}


def tool_catalog(role: str) -> list[dict[str, Any]]:
    permitted = permissions_for(role)
    catalog: list[dict[str, Any]] = []
    for spec in TOOL_SPECS.values():
        catalog.append(
            {
                "name": spec.name,
                "description": spec.description,
                "risk": spec.risk.value,
                "requires_approval": spec.requires_approval,
                "allowed_roles": list(spec.roles),
                "allowed_for_caller": role in spec.roles,
                "parameters": spec.parameters,
                "category": spec.category,
                "permissions": sorted(permitted),
            }
        )
    return catalog


class ToolExecutor:
    """Validates arguments, enforces emptiness-of-shell and executes a tool handler."""

    async def execute(self, ctx: ToolContext, tool_name: str, args: dict[str, Any]) -> ToolResult:
        spec: ToolSpec | None = TOOL_SPECS.get(tool_name)
        started = time.perf_counter()
        if spec is None:
            return ToolResult(
                ok=False,
                error=f"unknown tool '{tool_name}'",
                error_code="unknown_tool",
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        handler = HANDLERS.get(tool_name)
        if handler is None:  # pragma: no cover - registry is static
            return ToolResult(
                ok=False, error=f"tool '{tool_name}' has no handler", error_code="not_implemented"
            )
        try:
            result = await handler(ctx, args or {})
        except ValidationError as exc:
            errors = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
            )
            result = ToolResult(
                ok=False, error=f"invalid arguments: {errors}", error_code="invalid_arguments"
            )
        except SandboxError as exc:
            result = ToolResult(
                ok=False,
                error=exc.message,
                error_code=exc.code,
                data={"details": exc.details, "status": exc.status_code},
            )
        except Exception as exc:  # noqa: BLE001 - tool failures must never crash the run
            result = ToolResult(
                ok=False, error=f"tool execution failed: {exc}", error_code="tool_error"
            )
        result.latency_ms = result.latency_ms or int((time.perf_counter() - started) * 1000)
        return result
