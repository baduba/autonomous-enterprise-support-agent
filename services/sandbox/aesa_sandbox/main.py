from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from aesa_core.config import Settings, get_settings
from aesa_core.db import Database
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import SandboxContext, sandbox_context
from .deps import get_session
from .models import (
    Base as SandboxBase,
)
from .models import (
    SBAccount,
    SBArticle,
    SBAsset,
    SBAudit,
    SBDisk,
    SBIdempotency,
    SBLog,
    SBMetric,
    SBService,
    SBTicket,
    SBUser,
    utcnow,
)
from .seed import seed_if_empty

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("aesa.sandbox")

router = APIRouter(prefix="/v1")


def error(code: str, message: str, http_status: int, **details: Any) -> HTTPException:
    return HTTPException(
        status_code=http_status,
        detail={"error": {"code": code, "message": message, "details": details or None}},
    )


async def audit(
    session: AsyncSession,
    ctx: SandboxContext,
    action: str,
    resource: str,
    outcome: str,
    payload: dict[str, Any],
) -> None:
    session.add(
        SBAudit(
            tenant_id=ctx.tenant_id,
            actor=ctx.actor,
            actor_role=ctx.role,
            action=action,
            resource=resource,
            outcome=outcome,
            payload=payload,
        )
    )


async def _stored_response(
    session: AsyncSession, ctx: SandboxContext, key: str | None, endpoint: str
) -> dict[str, Any] | None:
    if not key:
        return None
    row = await session.get(SBIdempotency, f"{ctx.tenant_id}:{key}")
    if row is None or row.endpoint != endpoint:
        return None
    return row.response


async def _store_response(
    session: AsyncSession,
    ctx: SandboxContext,
    key: str | None,
    endpoint: str,
    response: dict[str, Any],
) -> None:
    if not key:
        return
    session.add(
        SBIdempotency(
            key=f"{ctx.tenant_id}:{key}",
            tenant_id=ctx.tenant_id,
            endpoint=endpoint,
            response=response,
        )
    )


def _user_dict(user: SBUser) -> dict[str, Any]:
    return {
        "email": user.email,
        "display_name": user.display_name,
        "department": user.department,
        "manager_email": user.manager_email,
        "is_contractor": user.is_contractor,
        "status": user.status,
    }


def _account_dict(account: SBAccount) -> dict[str, Any]:
    return {
        "username": account.username,
        "email": account.email,
        "status": account.status,
        "failed_attempts": account.failed_attempts,
        "mfa_enabled": account.mfa_enabled,
        "locked_reason": account.locked_reason,
        "unlock_count": account.unlock_count,
        "last_login_at": account.last_login_at.isoformat() if account.last_login_at else None,
    }


def _ticket_dict(ticket: SBTicket) -> dict[str, Any]:
    return {
        "ref": ticket.ref,
        "subject": ticket.subject,
        "description": ticket.description,
        "requester_email": ticket.requester_email,
        "severity": ticket.severity,
        "status": ticket.status,
        "assignee": ticket.assignee,
        "resolution": ticket.resolution,
        "created_at": ticket.created_at.isoformat(),
        "updated_at": ticket.updated_at.isoformat(),
    }


# --------------------------------------------------------------------------- identity
@router.get("/identity/users/{email}")
async def get_user_identity(
    email: str,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    user = (
        await session.execute(
            select(SBUser).where(SBUser.tenant_id == ctx.tenant_id, SBUser.email == email.lower())
        )
    ).scalar_one_or_none()
    if user is None:
        raise error("user_not_found", f"user '{email}' not found in tenant", 404)
    accounts = (
        (
            await session.execute(
                select(SBAccount).where(
                    SBAccount.tenant_id == ctx.tenant_id, SBAccount.email == user.email
                )
            )
        )
        .scalars()
        .all()
    )
    return {"user": _user_dict(user), "accounts": [_account_dict(a) for a in accounts]}


@router.get("/identity/accounts/{username}")
async def get_account_status(
    username: str,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    account = (
        await session.execute(
            select(SBAccount).where(
                SBAccount.tenant_id == ctx.tenant_id, SBAccount.username == username
            )
        )
    ).scalar_one_or_none()
    if account is None:
        raise error("account_not_found", f"account '{username}' not found", 404)
    return _account_dict(account)


class UnlockRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=300)
    requested_by: str = Field(min_length=1, max_length=254)


@router.post("/identity/accounts/{username}/unlock")
async def unlock_account(
    username: str,
    body: UnlockRequest,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    ctx.require("account:unlock")
    endpoint = f"unlock:{username}"
    if (cached := await _stored_response(session, ctx, idempotency_key, endpoint)) is not None:
        return cached

    account = (
        await session.execute(
            select(SBAccount).where(
                SBAccount.tenant_id == ctx.tenant_id, SBAccount.username == username
            )
        )
    ).scalar_one_or_none()
    if account is None:
        raise error("account_not_found", f"account '{username}' not found", 404)
    if account.status == "disabled":
        await audit(
            session, ctx, "account.unlock", username, "denied", {"reason": "disabled_by_hr"}
        )
        await session.commit()
        raise error("account_disabled", "account disabled by HR cannot be unlocked", 409)
    if account.status == "active":
        return {"changed": False, **_account_dict(account)}

    before = account.status
    account.status = "active"
    account.failed_attempts = 0
    account.locked_reason = None
    account.unlock_count += 1
    await audit(
        session,
        ctx,
        "account.unlock",
        username,
        "ok",
        {
            "before": before,
            "reason": body.reason,
            "requested_by": body.requested_by,
            "actor": ctx.actor,
            "role": ctx.role,
        },
    )
    response = {"changed": True, "previous_status": before, **_account_dict(account)}
    await _store_response(session, ctx, idempotency_key, endpoint, response)
    await session.commit()
    return response


# ------------------------------------------------------------------------- monitoring
@router.get("/monitoring/services")
async def list_services(
    ctx: SandboxContext = Depends(sandbox_context), session: AsyncSession = Depends(get_session)
):
    rows = (
        (
            await session.execute(
                select(SBService)
                .where(SBService.tenant_id == ctx.tenant_id)
                .order_by(SBService.name)
            )
        )
        .scalars()
        .all()
    )
    return {
        "services": [
            {
                "name": row.name,
                "display_name": row.display_name,
                "status": row.status,
                "version": row.version,
                "owner_team": row.owner_team,
                "dependencies": row.dependencies,
                "restart_count": row.restart_count,
            }
            for row in rows
        ]
    }


async def _service(session: AsyncSession, tenant: str, name: str) -> SBService:
    service = (
        await session.execute(
            select(SBService).where(SBService.tenant_id == tenant, SBService.name == name)
        )
    ).scalar_one_or_none()
    if service is None:
        raise error("service_not_found", f"service '{name}' not found", 404)
    return service


@router.get("/monitoring/services/{name}")
async def get_service_status(
    name: str,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    service = await _service(session, ctx.tenant_id, name)
    dependencies = []
    for dep_name in service.dependencies:
        dep = (
            await session.execute(
                select(SBService).where(
                    SBService.tenant_id == ctx.tenant_id, SBService.name == dep_name
                )
            )
        ).scalar_one_or_none()
        dependencies.append({"name": dep_name, "status": dep.status if dep else "unknown"})
    return {
        "name": service.name,
        "display_name": service.display_name,
        "status": service.status,
        "version": service.version,
        "owner_team": service.owner_team,
        "environment": service.environment,
        "dependencies": dependencies,
        "restart_count": service.restart_count,
        "last_restart_at": service.last_restart_at.isoformat() if service.last_restart_at else None,
    }


@router.get("/monitoring/services/{name}/metrics")
async def query_metrics(
    name: str,
    minutes: int = Query(default=30, ge=5, le=1440),
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    await _service(session, ctx.tenant_id, name)
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    rows = (
        (
            await session.execute(
                select(SBMetric)
                .where(
                    SBMetric.tenant_id == ctx.tenant_id,
                    SBMetric.service == name,
                    SBMetric.ts >= since,
                )
                .order_by(SBMetric.ts.desc())
                .limit(200)
            )
        )
        .scalars()
        .all()
    )
    series: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        series.setdefault(row.metric, []).append(
            {"value": row.value, "unit": row.unit, "ts": row.ts.isoformat()}
        )
    latest = {metric: points[0]["value"] for metric, points in series.items()}
    return {"service": name, "window_minutes": minutes, "latest": latest, "series": series}


@router.get("/monitoring/logs")
async def query_logs(
    service: str | None = Query(default=None),
    level: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(SBLog).where(SBLog.tenant_id == ctx.tenant_id)
    if service:
        stmt = stmt.where(SBLog.service == service)
    if level:
        stmt = stmt.where(SBLog.level == level.upper())
    rows = (await session.execute(stmt.order_by(SBLog.ts.desc()).limit(limit))).scalars().all()
    return {
        "count": len(rows),
        "logs": [
            {
                "service": row.service,
                "level": row.level,
                "message": row.message,
                "request_id": row.request_id,
                "ts": row.ts.isoformat(),
            }
            for row in rows
        ],
    }


# ----------------------------------------------------------------------- infrastructure
@router.get("/infra/hosts/{host}/disk")
async def get_disk_usage(
    host: str,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    rows = (
        (
            await session.execute(
                select(SBDisk).where(SBDisk.tenant_id == ctx.tenant_id, SBDisk.host == host)
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        raise error("host_not_found", f"host '{host}' not found", 404)
    return {
        "host": host,
        "volumes": [
            {
                "path": row.path,
                "total_gb": row.total_gb,
                "used_gb": round(row.used_gb, 2),
                "used_pct": round(100 * row.used_gb / row.total_gb, 2),
                "cleanup_candidates": row.cleanup_candidates,
                "last_cleanup_at": row.last_cleanup_at.isoformat() if row.last_cleanup_at else None,
            }
            for row in rows
        ],
    }


class CleanupRequest(BaseModel):
    path: str = Field(min_length=1, max_length=200)
    categories: list[str] = Field(min_length=1, max_length=10)
    reason: str = Field(min_length=3, max_length=300)


@router.post("/infra/hosts/{host}/cleanup")
async def cleanup_disk(
    host: str,
    body: CleanupRequest,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    ctx.require("infra:operate")
    endpoint = f"cleanup:{host}:{body.path}"
    if (cached := await _stored_response(session, ctx, idempotency_key, endpoint)) is not None:
        return cached

    disk = (
        await session.execute(
            select(SBDisk).where(
                SBDisk.tenant_id == ctx.tenant_id, SBDisk.host == host, SBDisk.path == body.path
            )
        )
    ).scalar_one_or_none()
    if disk is None:
        raise error("volume_not_found", f"volume '{body.path}' not found on '{host}'", 404)

    candidates = {c["category"]: c for c in disk.cleanup_candidates}
    unknown = [c for c in body.categories if c not in candidates]
    if unknown:
        raise error(
            "invalid_cleanup_target", "categories not in cleanup candidates", 422, unknown=unknown
        )
    ineligible = [c for c in body.categories if not candidates[c].get("eligible", False)]
    if ineligible:
        await audit(
            session,
            ctx,
            "disk.cleanup",
            f"{host}:{body.path}",
            "denied",
            {"categories": ineligible, "reason": "policy_ineligible"},
        )
        await session.commit()
        raise error(
            "cleanup_not_allowed",
            "one or more categories are protected by retention policy",
            409,
            ineligible=ineligible,
        )

    before = disk.used_gb
    freed = sum(float(candidates[c]["size_gb"]) for c in body.categories)
    disk.used_gb = max(0.0, round(disk.used_gb - freed, 2))
    disk.cleanup_candidates = [
        c for c in disk.cleanup_candidates if c["category"] not in body.categories
    ]
    disk.last_cleanup_at = utcnow()
    await audit(
        session,
        ctx,
        "disk.cleanup",
        f"{host}:{body.path}",
        "ok",
        {"categories": body.categories, "freed_gb": freed, "reason": body.reason},
    )
    response = {
        "host": host,
        "path": body.path,
        "freed_gb": round(freed, 2),
        "used_gb_before": round(before, 2),
        "used_gb_after": round(disk.used_gb, 2),
        "used_pct_after": round(100 * disk.used_gb / disk.total_gb, 2),
        "cleaned": body.categories,
    }
    await _store_response(session, ctx, idempotency_key, endpoint, response)
    await session.commit()
    return response


class RestartRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


@router.post("/infra/services/{name}/restart")
async def restart_service(
    name: str,
    body: RestartRequest,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    ctx.require("infra:operate")
    endpoint = f"restart:{name}"
    if (cached := await _stored_response(session, ctx, idempotency_key, endpoint)) is not None:
        return cached

    service = await _service(session, ctx.tenant_id, name)
    before = service.status
    service.status = "healthy"
    service.restart_count += 1
    service.last_restart_at = utcnow()
    session.add(
        SBLog(
            tenant_id=ctx.tenant_id,
            service=name,
            level="INFO",
            message=f"service restarted by {ctx.actor} (reason: {body.reason})",
        )
    )

    recovered_dependency = None
    if name == "payments-api":
        db = await _service(session, ctx.tenant_id, "payments-db")
        db.status = "healthy"
        recovered_dependency = db.name
        for metric, value, unit in (
            ("error_rate", 0.0, "ratio"),
            ("latency_p95", 210.0, "ms"),
            ("db_pool_saturation", 0.21, "ratio"),
            ("connections_active", 42.0, "count"),
        ):
            session.add(
                SBMetric(
                    tenant_id=ctx.tenant_id,
                    service="payments-db" if metric == "connections_active" else name,
                    metric=metric,
                    value=value,
                    unit=unit,
                )
            )
        session.add(
            SBLog(
                tenant_id=ctx.tenant_id,
                service=name,
                level="INFO",
                message="connection pool reinitialised, 156 idle connections released",
            )
        )

    await audit(
        session,
        ctx,
        "service.restart",
        name,
        "ok",
        {"before": before, "reason": body.reason, "actor": ctx.actor},
    )
    response = {
        "service": name,
        "previous_status": before,
        "status": service.status,
        "restart_count": service.restart_count,
        "recovered_dependency": recovered_dependency,
    }
    await _store_response(session, ctx, idempotency_key, endpoint, response)
    await session.commit()
    return response


@router.get("/infra/assets")
async def list_assets(
    owner: str | None = Query(default=None),
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(SBAsset).where(SBAsset.tenant_id == ctx.tenant_id)
    if owner:
        stmt = stmt.where(SBAsset.owner_email == owner)
    rows = (await session.execute(stmt.order_by(SBAsset.hostname))).scalars().all()
    return {
        "assets": [
            {
                "hostname": row.hostname,
                "kind": row.kind,
                "owner_email": row.owner_email,
                "criticality": row.criticality,
                "environment": row.environment,
                "tags": row.tags,
            }
            for row in rows
        ]
    }


# ---------------------------------------------------------------------- knowledge base
@router.get("/kb/articles")
async def search_articles(
    q: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(SBArticle).where(SBArticle.tenant_id == ctx.tenant_id)
    rows = (await session.execute(stmt.order_by(SBArticle.doc_key))).scalars().all()
    visible = [row for row in rows if not row.acl_roles or ctx.role in row.acl_roles]
    if q:
        needle = q.lower()
        visible = [
            row for row in visible if needle in row.title.lower() or needle in row.body.lower()
        ]
    return {
        "count": len(visible[:limit]),
        "articles": [
            {
                "doc_key": row.doc_key,
                "title": row.title,
                "body": row.body,
                "acl_roles": row.acl_roles,
                "updated_at": row.updated_at.isoformat(),
            }
            for row in visible[:limit]
        ],
    }


@router.get("/kb/articles/{doc_key}")
async def get_article(
    doc_key: str,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    row = (
        await session.execute(
            select(SBArticle).where(
                SBArticle.tenant_id == ctx.tenant_id, SBArticle.doc_key == doc_key
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise error("article_not_found", f"article '{doc_key}' not found", 404)
    if row.acl_roles and ctx.role not in row.acl_roles:
        await audit(session, ctx, "kb.read", doc_key, "denied", {"role": ctx.role})
        await session.commit()
        raise error("forbidden", "role is not allowed to read this document", 403)
    return {
        "doc_key": row.doc_key,
        "title": row.title,
        "body": row.body,
        "acl_roles": row.acl_roles,
    }


# ------------------------------------------------------------------------ service desk
@router.get("/desk/tickets")
async def list_tickets(
    status_filter: str | None = Query(default=None, alias="status"),
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    stmt = select(SBTicket).where(SBTicket.tenant_id == ctx.tenant_id)
    if status_filter:
        stmt = stmt.where(SBTicket.status == status_filter)
    rows = (await session.execute(stmt.order_by(SBTicket.ref))).scalars().all()
    return {"tickets": [_ticket_dict(row) for row in rows]}


class TicketCreate(BaseModel):
    subject: str = Field(min_length=3, max_length=200)
    description: str = Field(default="", max_length=4000)
    requester_email: str = Field(min_length=3, max_length=254)
    severity: str = Field(default="P3", pattern="^P[1-4]$")


@router.post("/desk/tickets", status_code=201)
async def create_ticket(
    body: TicketCreate,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    prefix = 2000 if ctx.tenant_id == "tenant-globex" else 1000
    count = (
        await session.execute(
            select(func.count(SBTicket.id)).where(SBTicket.tenant_id == ctx.tenant_id)
        )
    ).scalar_one()
    ref = f"TKT-{prefix + count + 1}"
    ticket = SBTicket(
        tenant_id=ctx.tenant_id,
        ref=ref,
        subject=body.subject,
        description=body.description,
        requester_email=body.requester_email,
        severity=body.severity,
        status="open",
    )
    session.add(ticket)
    await audit(session, ctx, "ticket.create", ref, "ok", {"subject": body.subject})
    await session.commit()
    return _ticket_dict(ticket)


class TicketUpdate(BaseModel):
    status: str | None = Field(default=None, pattern="^(open|in_progress|resolved|escalated)$")
    assignee: str | None = Field(default=None, max_length=120)
    severity: str | None = Field(default=None, pattern="^P[1-4]$")
    note: str | None = Field(default=None, max_length=2000)


async def _ticket(session: AsyncSession, tenant: str, ref: str) -> SBTicket:
    ticket = (
        await session.execute(
            select(SBTicket).where(SBTicket.tenant_id == tenant, SBTicket.ref == ref)
        )
    ).scalar_one_or_none()
    if ticket is None:
        raise error("ticket_not_found", f"ticket '{ref}' not found", 404)
    return ticket


@router.patch("/desk/tickets/{ref}")
async def update_ticket(
    ref: str,
    body: TicketUpdate,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    ctx.require("ticket:write")
    ticket = await _ticket(session, ctx.tenant_id, ref)
    changes: dict[str, Any] = {}
    for field_name in ("status", "assignee", "severity"):
        value = getattr(body, field_name)
        if value is not None and getattr(ticket, field_name) != value:
            changes[field_name] = value
            setattr(ticket, field_name, value)
    ticket.updated_at = utcnow()
    await audit(session, ctx, "ticket.update", ref, "ok", {"changes": changes, "note": body.note})
    await session.commit()
    return _ticket_dict(ticket)


class ResolveRequest(BaseModel):
    resolution: str = Field(min_length=3, max_length=2000)


@router.post("/desk/tickets/{ref}/resolve")
async def resolve_ticket(
    ref: str,
    body: ResolveRequest,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    ctx.require("ticket:write")
    ticket = await _ticket(session, ctx.tenant_id, ref)
    ticket.status = "resolved"
    ticket.resolution = body.resolution
    ticket.updated_at = utcnow()
    await audit(session, ctx, "ticket.resolve", ref, "ok", {"resolution": body.resolution})
    await session.commit()
    return _ticket_dict(ticket)


class EscalateRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
    assignee: str = Field(default="tier2-oncall", max_length=120)


@router.post("/desk/tickets/{ref}/escalate")
async def escalate_ticket(
    ref: str,
    body: EscalateRequest,
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    ctx.require("ticket:write")
    ticket = await _ticket(session, ctx.tenant_id, ref)
    ticket.status = "escalated"
    ticket.assignee = body.assignee
    ticket.updated_at = utcnow()
    await audit(
        session,
        ctx,
        "ticket.escalate",
        ref,
        "ok",
        {"reason": body.reason, "assignee": body.assignee},
    )
    await session.commit()
    return _ticket_dict(ticket)


@router.get("/audit")
async def list_sandbox_audit(
    limit: int = Query(default=100, ge=1, le=500),
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    rows = (
        (
            await session.execute(
                select(SBAudit)
                .where(SBAudit.tenant_id == ctx.tenant_id)
                .order_by(SBAudit.ts.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return {
        "entries": [
            {
                "actor": row.actor,
                "role": row.actor_role,
                "action": row.action,
                "resource": row.resource,
                "outcome": row.outcome,
                "payload": row.payload,
                "ts": row.ts.isoformat(),
            }
            for row in rows
        ]
    }


@router.post("/admin/reset")
async def admin_reset(
    ctx: SandboxContext = Depends(sandbox_context),
    session: AsyncSession = Depends(get_session),
):
    if ctx.role != "admin":
        raise error("forbidden", "admin role required", 403)
    from .seed import reset_seed

    await reset_seed(session)
    await audit(session, ctx, "admin.reset", "sandbox", "ok", {})
    await session.commit()
    return {"reset": True}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = settings
        app.state.db = Database(settings.sandbox_database_url, metadata=SandboxBase.metadata)
        await app.state.db.create_all()
        async with app.state.db.session() as session:
            created = await seed_if_empty(session)
            if created:
                logger.info("sandbox seeded with synthetic data")
        yield
        await app.state.db.dispose()

    app = FastAPI(
        title="AESA Sandbox Corporate Systems",
        version="0.1.0",
        description=(
            "Synthetic identity provider, service desk, monitoring, infrastructure, "
            "asset inventory and knowledge base. All data is fictional."
        ),
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "service": "sandbox"}

    @app.get("/readyz")
    async def readyz(request: Request):
        ok = await request.app.state.db.ping()
        return {"status": "ok" if ok else "degraded", "database": ok}

    @app.get("/metrics")
    async def metrics():
        """O Prometheus raspa o sandbox também: sem isso o alvo fica 'down' e o
        tempo de resposta do alvo (o sistema que o agente opera) desaparece."""
        from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

        return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


app = create_app()
