from __future__ import annotations

from aesa_core.audit import verify_chain
from aesa_core.models import AuditEntry
from aesa_core.schemas import AuditOut, Page
from aesa_core.security import Principal
from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, require_permission

router = APIRouter(prefix="/audit", tags=["governance"])


@router.get("", response_model=Page[AuditOut])
async def list_audit(
    action: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(require_permission("audit:read")),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(AuditEntry).where(AuditEntry.tenant_id == principal.tenant_id)
    if action:
        stmt = stmt.where(AuditEntry.action == action)
    from sqlalchemy import func

    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (await session.execute(stmt.order_by(AuditEntry.seq.desc()).limit(limit).offset(offset)))
        .scalars()
        .all()
    )
    return Page[AuditOut](items=list(rows), total=total, limit=limit, offset=offset)


@router.get("/verify")
async def verify(
    principal: Principal = Depends(require_permission("audit:read")),
    session: AsyncSession = Depends(get_db),
):
    result = await verify_chain(session, principal.tenant_id)
    return {"tenant_id": principal.tenant_id, **result}
