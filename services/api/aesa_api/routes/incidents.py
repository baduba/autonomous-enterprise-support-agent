from __future__ import annotations

from datetime import UTC, datetime

from aesa_core.models import Incident
from aesa_core.schemas import IncidentOut, Page
from aesa_core.security import Principal, has_permission
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, get_principal

router = APIRouter(prefix="/incidents", tags=["incidents"])


@router.get("", response_model=Page[IncidentOut])
async def list_incidents(
    status_filter: str | None = Query(default=None, alias="status"),
    severity: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(Incident).where(Incident.tenant_id == principal.tenant_id)
    if status_filter:
        stmt = stmt.where(Incident.status == status_filter)
    if severity:
        stmt = stmt.where(Incident.severity == severity)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await session.execute(
                stmt.order_by(Incident.created_at.desc()).limit(limit).offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[IncidentOut](items=list(rows), total=total, limit=limit, offset=offset)


@router.get("/stats")
async def incident_stats(
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    rows = (
        await session.execute(
            select(Incident.status, func.count(Incident.id))
            .where(Incident.tenant_id == principal.tenant_id)
            .group_by(Incident.status)
        )
    ).all()
    by_severity = (
        await session.execute(
            select(Incident.severity, func.count(Incident.id))
            .where(Incident.tenant_id == principal.tenant_id)
            .group_by(Incident.severity)
        )
    ).all()
    now = datetime.now(UTC)
    sla_breached = (
        await session.execute(
            select(func.count(Incident.id)).where(
                Incident.tenant_id == principal.tenant_id,
                Incident.sla_due_at.is_not(None),
                Incident.sla_due_at < now,
                Incident.status.notin_(["resolved", "closed"]),
            )
        )
    ).scalar_one()
    return {
        "by_status": {row[0]: row[1] for row in rows},
        "by_severity": {row[0]: row[1] for row in by_severity},
        "sla_breached": sla_breached,
    }


async def _incident(session: AsyncSession, principal: Principal, ref: str) -> Incident:
    incident = (
        await session.execute(
            select(Incident).where(Incident.tenant_id == principal.tenant_id, Incident.ref == ref)
        )
    ).scalar_one_or_none()
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "error": {"code": "incident_not_found", "message": f"incident {ref} not found"}
            },
        )
    return incident


@router.get("/{ref}", response_model=IncidentOut)
async def get_incident(
    ref: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    return await _incident(session, principal, ref)


@router.patch("/{ref}", response_model=IncidentOut)
async def update_incident(
    ref: str,
    payload: dict,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    if not has_permission(principal.role, "incident:write"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": {"code": "forbidden", "message": "role cannot update incidents"}},
        )
    incident = await _incident(session, principal, ref)
    for field_name in ("status", "assignee", "severity", "resolution"):
        if field_name in payload and payload[field_name] is not None:
            setattr(incident, field_name, payload[field_name])
    incident.updated_at = datetime.now(UTC)
    await session.commit()
    return incident
