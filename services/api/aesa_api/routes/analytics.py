from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta
from typing import Any

from aesa_core.config import Settings
from aesa_core.finops import budget_snapshot, financial_impact
from aesa_core.models import (
    Approval,
    AuditEntry,
    ChatSession,
    Incident,
    LLMUsage,
    RunStep,
    ToolCall,
    WorkflowRun,
)
from aesa_core.schemas import DashboardSummary, FinOpsSummary, UsageBucket
from aesa_core.security import Principal
from aesa_core.timeutil import ensure_utc
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, get_settings_dep, require_permission

router = APIRouter(tags=["analytics"])


def _percentile(values: list[int], pct: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((pct / 100) * (len(ordered) - 1)))))
    return ordered[index]


@router.get("/metrics/summary", response_model=DashboardSummary)
async def metrics_summary(
    hours: int = Query(default=24, ge=1, le=720),
    principal: Principal = Depends(require_permission("metrics:read")),
    session: AsyncSession = Depends(get_db),
):
    since = datetime.now(UTC) - timedelta(hours=hours)
    tenant = principal.tenant_id

    sessions_total = (
        await session.execute(
            select(func.count(ChatSession.id)).where(
                ChatSession.tenant_id == tenant, ChatSession.created_at >= since
            )
        )
    ).scalar_one()
    sessions_active = (
        await session.execute(
            select(func.count(ChatSession.id)).where(
                ChatSession.tenant_id == tenant, ChatSession.status == "active"
            )
        )
    ).scalar_one()
    runs = (
        (
            await session.execute(
                select(WorkflowRun).where(
                    WorkflowRun.tenant_id == tenant, WorkflowRun.started_at >= since
                )
            )
        )
        .scalars()
        .all()
    )
    runs_completed = sum(1 for run in runs if run.status == "completed")
    runs_escalated = sum(1 for run in runs if run.status == "escalated")
    runs_failed = sum(1 for run in runs if run.status == "failed")
    durations: list[int] = []
    for run in runs:
        recorded = (run.state or {}).get("duration_ms")
        if isinstance(recorded, int):
            durations.append(recorded)
        elif run.finished_at is not None:
            durations.append(int((run.finished_at - run.started_at).total_seconds() * 1000))

    first_steps = (
        (
            await session.execute(
                select(RunStep).where(
                    RunStep.tenant_id == tenant,
                    RunStep.seq == 1,
                    RunStep.created_at >= since,
                )
            )
        )
        .scalars()
        .all()
    )
    ttft = [step.latency_ms for step in first_steps]

    tool_total = (
        await session.execute(
            select(func.count(ToolCall.id)).where(
                ToolCall.tenant_id == tenant, ToolCall.started_at >= since
            )
        )
    ).scalar_one()
    tool_ok = (
        await session.execute(
            select(func.count(ToolCall.id)).where(
                ToolCall.tenant_id == tenant, ToolCall.started_at >= since, ToolCall.status == "ok"
            )
        )
    ).scalar_one()
    policy_blocks = (
        await session.execute(
            select(func.count(AuditEntry.id)).where(
                AuditEntry.tenant_id == tenant,
                AuditEntry.action == "policy.evaluated",
                AuditEntry.decision == "deny",
                AuditEntry.created_at >= since,
            )
        )
    ).scalar_one()
    approvals_pending = (
        await session.execute(
            select(func.count(Approval.id)).where(
                Approval.tenant_id == tenant, Approval.status == "pending"
            )
        )
    ).scalar_one()
    incidents_open = (
        await session.execute(
            select(func.count(Incident.id)).where(
                Incident.tenant_id == tenant,
                Incident.status.in_(["open", "in_progress", "escalated"]),
            )
        )
    ).scalar_one()
    tokens = (
        await session.execute(
            select(
                func.coalesce(func.sum(LLMUsage.prompt_tokens + LLMUsage.completion_tokens), 0),
                func.coalesce(func.sum(LLMUsage.cost_usd), 0.0),
            ).where(LLMUsage.tenant_id == tenant, LLMUsage.created_at >= since)
        )
    ).one()

    by_scenario: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    buckets: dict[str, dict[str, float]] = {}
    for run in runs:
        scenario = run.scenario or "unclassified"
        by_scenario[scenario] = by_scenario.get(scenario, 0) + 1
        severity = (run.state or {}).get("severity") or "unknown"
        by_severity[severity] = by_severity.get(severity, 0) + 1
        key = run.started_at.strftime("%Y-%m-%dT%H:00")
        bucket = buckets.setdefault(key, {"runs": 0, "cost_usd": 0.0})
        bucket["runs"] += 1

    usage_rows = (
        await session.execute(
            select(LLMUsage.created_at, LLMUsage.cost_usd).where(
                LLMUsage.tenant_id == tenant, LLMUsage.created_at >= since
            )
        )
    ).all()
    for created_at, cost in usage_rows:
        key = created_at.strftime("%Y-%m-%dT%H:00")
        bucket = buckets.setdefault(key, {"runs": 0, "cost_usd": 0.0})
        bucket["cost_usd"] = round(bucket["cost_usd"] + float(cost or 0.0), 6)

    return DashboardSummary(
        window_hours=hours,
        sessions_total=int(sessions_total),
        sessions_active=int(sessions_active),
        runs_total=len(runs),
        runs_completed=runs_completed,
        runs_escalated=runs_escalated,
        runs_failed=runs_failed,
        autonomous_resolution_rate=round(runs_completed / len(runs), 4) if runs else 0.0,
        escalation_rate=round(runs_escalated / len(runs), 4) if runs else 0.0,
        tool_success_rate=round(tool_ok / tool_total, 4) if tool_total else 0.0,
        policy_blocks=int(policy_blocks),
        approvals_pending=int(approvals_pending),
        incidents_open=int(incidents_open),
        p50_latency_ms=_percentile(durations, 50),
        p95_latency_ms=_percentile(durations, 95),
        p99_latency_ms=_percentile(durations, 99),
        ttft_ms_p50=_percentile(ttft, 50),
        tokens_total=int(tokens[0]),
        cost_usd_total=round(float(tokens[1]), 6),
        data_source="real-telemetry",
        by_scenario=by_scenario,
        by_severity=by_severity,
        timeseries=[
            {"ts": key, **{k: round(v, 6) if isinstance(v, float) else v for k, v in value.items()}}
            for key, value in sorted(buckets.items())
        ],
    )


@router.get("/finops/summary", response_model=FinOpsSummary)
async def finops_summary(
    days: int = Query(default=30, ge=1, le=365),
    principal: Principal = Depends(require_permission("metrics:read")),
    session: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
):
    since = datetime.now(UTC) - timedelta(days=days)
    tenant = principal.tenant_id
    rows = (
        await session.execute(
            select(
                LLMUsage.model,
                func.count(LLMUsage.id),
                func.coalesce(func.sum(LLMUsage.prompt_tokens), 0),
                func.coalesce(func.sum(LLMUsage.completion_tokens), 0),
                func.coalesce(func.sum(LLMUsage.cost_usd), 0.0),
            )
            .where(LLMUsage.tenant_id == tenant, LLMUsage.created_at >= since)
            .group_by(LLMUsage.model)
        )
    ).all()
    by_model = [
        UsageBucket(
            key=row[0],
            requests=int(row[1]),
            prompt_tokens=int(row[2]),
            completion_tokens=int(row[3]),
            cost_usd=round(float(row[4]), 6),
        )
        for row in rows
    ]
    total_requests = sum(bucket.requests for bucket in by_model)
    total_cost = sum(bucket.cost_usd for bucket in by_model)
    simulated = (
        await session.execute(
            select(func.count(LLMUsage.id)).where(
                LLMUsage.tenant_id == tenant,
                LLMUsage.created_at >= since,
                LLMUsage.simulated.is_(True),
            )
        )
    ).scalar_one()
    cached = (
        await session.execute(
            select(func.count(LLMUsage.id)).where(
                LLMUsage.tenant_id == tenant,
                LLMUsage.created_at >= since,
                LLMUsage.cached.is_(True),
            )
        )
    ).scalar_one()
    avg_latency = (
        await session.execute(
            select(func.coalesce(func.avg(LLMUsage.latency_ms), 0)).where(
                LLMUsage.tenant_id == tenant, LLMUsage.created_at >= since
            )
        )
    ).scalar_one()
    sessions_with_usage = (
        await session.execute(
            select(func.count(func.distinct(LLMUsage.session_id))).where(
                LLMUsage.tenant_id == tenant, LLMUsage.created_at >= since
            )
        )
    ).scalar_one()
    completed = (
        await session.execute(
            select(func.count(WorkflowRun.id)).where(
                WorkflowRun.tenant_id == tenant,
                WorkflowRun.started_at >= since,
                WorkflowRun.status == "completed",
            )
        )
    ).scalar_one()
    escalated = (
        await session.execute(
            select(func.count(WorkflowRun.id)).where(
                WorkflowRun.tenant_id == tenant,
                WorkflowRun.started_at >= since,
                WorkflowRun.status == "escalated",
            )
        )
    ).scalar_one()
    sessions_total = (
        await session.execute(
            select(func.count(ChatSession.id)).where(
                ChatSession.tenant_id == tenant, ChatSession.created_at >= since
            )
        )
    ).scalar_one()

    stage_rows = (
        await session.execute(
            select(
                LLMUsage.stage,
                func.count(LLMUsage.id),
                func.coalesce(func.sum(LLMUsage.prompt_tokens), 0),
                func.coalesce(func.sum(LLMUsage.completion_tokens), 0),
                func.coalesce(func.sum(LLMUsage.cost_usd), 0.0),
            )
            .where(LLMUsage.tenant_id == tenant, LLMUsage.created_at >= since)
            .group_by(LLMUsage.stage)
        )
    ).all()
    by_stage = [
        UsageBucket(
            key=row[0] or "unknown",
            requests=int(row[1]),
            prompt_tokens=int(row[2]),
            completion_tokens=int(row[3]),
            cost_usd=round(float(row[4]), 6),
        )
        for row in stage_rows
    ]

    # Attribution, not direct measurement: a run's cost is assigned to the tool it
    # executed. Labelled as attribution in the UI so it is never read as exact.
    tool_rows = (
        await session.execute(
            select(
                ToolCall.tool,
                func.count(func.distinct(ToolCall.run_id)),
                func.coalesce(func.sum(LLMUsage.cost_usd), 0.0),
            )
            .join(LLMUsage, LLMUsage.run_id == ToolCall.run_id)
            .where(
                ToolCall.tenant_id == tenant,
                ToolCall.status == "ok",
                ToolCall.risk.in_(["low", "high"]),
                ToolCall.started_at >= since,
            )
            .group_by(ToolCall.tool)
        )
    ).all()
    tool_cost = [
        {
            "tool": row[0],
            "runs": int(row[1]),
            "cost_usd": round(float(row[2]), 6),
            "cost_per_run_usd": round(float(row[2]) / int(row[1]), 8) if int(row[1]) else 0.0,
            "basis": "attributed: run cost assigned to the executed tool",
        }
        for row in tool_rows
    ]

    resolved_cost = (
        await session.execute(
            select(func.coalesce(func.sum(LLMUsage.cost_usd), 0.0)).where(
                LLMUsage.tenant_id == tenant,
                LLMUsage.created_at >= since,
                LLMUsage.run_id.in_(
                    select(WorkflowRun.id).where(
                        WorkflowRun.tenant_id == tenant,
                        WorkflowRun.status == "completed",
                        WorkflowRun.started_at >= since,
                    )
                ),
            )
        )
    ).scalar_one()
    avg_iterations = (
        await session.execute(
            select(func.coalesce(func.avg(WorkflowRun.iterations), 0)).where(
                WorkflowRun.tenant_id == tenant,
                WorkflowRun.status == "completed",
                WorkflowRun.started_at >= since,
            )
        )
    ).scalar_one()
    budget = await budget_snapshot(session, settings, tenant_id=tenant, user_id=principal.user_id)
    impact = financial_impact(
        settings,
        sessions_total=int(sessions_total),
        autonomous_resolutions=int(completed),
        inference_cost_usd=total_cost,
        escalations=int(escalated),
    )
    return FinOpsSummary(
        period_days=days,
        total_requests=int(total_requests),
        total_cost_usd=round(total_cost, 6),
        simulated_requests=int(simulated),
        real_requests=int(total_requests) - int(simulated),
        avg_cost_per_session_usd=round(total_cost / sessions_with_usage, 8)
        if sessions_with_usage
        else 0.0,
        avg_latency_ms=round(float(avg_latency), 2),
        cache_hit_rate=round(cached / total_requests, 4) if total_requests else 0.0,
        budget_user_usd_month=budget["user_limit_usd"],
        budget_tenant_usd_month=budget["tenant_limit_usd"],
        tenant_spend_usd_month=budget["tenant_spend_usd"],
        by_model=by_model,
        by_stage=by_stage,
        tool_cost=tool_cost,
        cost_per_resolved_incident_usd=(
            round(float(resolved_cost) / int(completed), 8) if completed else 0.0
        ),
        avg_agent_iterations=round(float(avg_iterations), 2),
        soft_alert=bool(budget["soft_alert"]),
        token_quota=settings.session_token_quota,
        projected=impact["estimated"],
        assumptions=impact["assumptions"],
    )


@router.get("/observability/overview")
async def observability_overview(
    request: Request,
    hours: int = Query(default=24, ge=1, le=720),
    principal: Principal = Depends(require_permission("metrics:read")),
    session: AsyncSession = Depends(get_db),
):
    dashboard = await metrics_summary(hours=hours, principal=principal, session=session)
    finops = await finops_summary(
        days=max(1, hours // 24),
        principal=principal,
        session=session,
        settings=request.app.state.settings,
    )
    router_snapshot = request.app.state.orchestrator.router.circuit_snapshot()
    # Fila de verdade é o status no Postgres. A lista `aesa:runs` no Redis é só um
    # sinal de "acorde" e já chegou a ter 1.075 ids com a fila vazia.
    queue_depth = int(
        (
            await session.execute(
                select(func.count())
                .select_from(WorkflowRun)
                .where(
                    WorkflowRun.tenant_id == principal.tenant_id,
                    WorkflowRun.status == "queued",
                )
            )
        ).scalar_one()
    )
    return {
        "dashboard": dashboard,
        "finops": finops,
        "runtime": {
            "llm_mode": request.app.state.settings.llm_mode,
            "llm_simulated": request.app.state.settings.llm_mode == "simulated",
            "circuits": router_snapshot,
            "queue_depth": queue_depth,
            "run_dispatch": request.app.state.settings.run_dispatch,
            "search_backend": request.app.state.settings.search_backend,
            "otel_enabled": request.app.state.settings.otel_enabled,
            "otel_endpoint": request.app.state.settings.otel_endpoint,
            "env": request.app.state.settings.env,
        },
    }


@router.get("/ops/runtime")
async def ops_runtime(
    request: Request,
    principal: Principal = Depends(require_permission("metrics:read")),
    session: AsyncSession = Depends(get_db),
):
    """Estado operacional com a fonte de cada número declarada.

    Regra: se o dado não existe, o campo vem `null` com o motivo em `unavailable`.
    Nada aqui é estimado sem rótulo.
    """
    settings = request.app.state.settings
    orchestrator = request.app.state.orchestrator
    redis = getattr(request.app.state, "redis", None)
    unavailable: dict[str, str] = {}

    counts = {}
    for status_value in ("queued", "running", "awaiting_approval", "completed", "failed"):
        counts[status_value] = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(WorkflowRun)
                    .where(
                        WorkflowRun.tenant_id == principal.tenant_id,
                        WorkflowRun.status == status_value,
                    )
                )
            ).scalar_one()
        )

    # Espera na fila: só existe para runs que passaram a ter `queued_at`.
    waits: list[float] = []
    rows = (
        await session.execute(
            select(WorkflowRun.queued_at, WorkflowRun.started_at)
            .where(
                WorkflowRun.tenant_id == principal.tenant_id,
                WorkflowRun.queued_at.is_not(None),
                WorkflowRun.started_at.is_not(None),
            )
            .order_by(WorkflowRun.started_at.desc())
            .limit(200)
        )
    ).all()
    for queued_at, started_at in rows:
        if queued_at is None or started_at is None:
            continue
        delta = (ensure_utc(started_at) - ensure_utc(queued_at)).total_seconds()
        if delta >= 0:
            waits.append(delta)
    waits.sort()

    def percentile(values: list[float], ratio: float) -> float | None:
        if not values:
            return None
        index = min(len(values) - 1, max(0, round(ratio * (len(values) - 1))))
        return round(values[index], 3)

    queue_wait = {
        "samples": len(waits),
        "p50_seconds": percentile(waits, 0.5),
        "p95_seconds": percentile(waits, 0.95),
    }
    if not waits:
        unavailable["queue_wait"] = (
            "sem runs com queued_at e started_at neste tenant; a coluna passou a ser "
            "preenchida após esta versão"
        )

    # Workers: leases ativos no Redis são a única visão que a API tem de outros
    # processos. Sem Redis, não há como saber — e o campo fica nulo.
    workers: dict[str, Any] = {
        "concurrency_per_process": settings.worker_concurrency,
        "instances": None,
        "active_runs": None,
        "capacity": None,
        "utilization": None,
    }
    if redis is None:
        unavailable["workers"] = "sem Redis: leases de worker não são visíveis entre processos"
    else:
        try:
            instances = 0
            async for _key in redis.scan_iter(match="aesa:worker:*", count=200):
                instances += 1
            active = 0
            async for key in redis.scan_iter(match="aesa:lease:*", count=200):
                if await redis.get(key):
                    active += 1
        except Exception:  # noqa: BLE001 - métrica nunca derruba o painel
            instances = 0
            active = 0
            unavailable["workers"] = "falha ao ler heartbeat/leases no Redis"
        else:
            capacity = instances * settings.worker_concurrency
            workers.update(
                {
                    "instances": instances,
                    "active_runs": active,
                    "capacity": capacity,
                    "utilization": round(active / capacity, 3) if capacity else None,
                }
            )

    dlq_items = []
    with contextlib.suppress(Exception):
        dlq_items = [
            item
            for item in await orchestrator.dlq.items()
            if item.get("tenant_id") == principal.tenant_id
        ]
    if redis is None:
        unavailable["dlq"] = "DLQ em memória do processo: não é compartilhada entre réplicas"

    recovered = None
    if redis is not None:
        with contextlib.suppress(Exception):
            recovered = int(await redis.get("aesa:stats:recovered_runs") or 0)
    if recovered is None:
        unavailable["recovered_runs"] = "contador vive no worker e é publicado no Redis"

    database_ok = await request.app.state.db.ping()
    redis_ok = False
    if redis is not None:
        with contextlib.suppress(Exception):
            redis_ok = bool(await redis.ping())

    return {
        "queue": {
            "queued": counts["queued"],
            "running": counts["running"],
            "awaiting_approval": counts["awaiting_approval"],
            "wait": queue_wait,
            "max_depth": settings.max_queue_depth,
        },
        "runs_by_status": counts,
        "workers": workers,
        "dlq": {"depth": len(dlq_items), "items": dlq_items[:20]},
        "circuits": orchestrator.router.circuit_snapshot(),
        "recovered_runs_total": recovered,
        "components": {
            "api": "up",
            "database": "up" if database_ok else "degraded",
            "redis": ("up" if redis_ok else "degraded") if redis is not None else "disabled",
            "worker": (
                "unknown"
                if workers["instances"] is None
                else (
                    "up"
                    if workers["instances"] > 0
                    else ("idle" if counts["queued"] == 0 else "down")
                )
            ),
        },
        "sources": {
            "queue": "SELECT count(*) FROM workflow_runs por status (este tenant)",
            "queue_wait": "started_at - queued_at das últimas 200 execuções",
            "workers": (
                "aesa:worker:* (heartbeat de 90s por processo) e aesa:lease:* (execuções ativas)"
            ),
            "dlq": "aesa:dlq no Redis, filtrada por tenant",
            "circuits": "estado em memória do router desta réplica",
            "recovered_runs_total": "aesa:stats:recovered_runs (incrementado pelo worker)",
        },
        "unavailable": unavailable,
    }
