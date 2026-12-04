"""Governança de IA: orçamentos, limites e bloqueios aplicados no backend.

A interface administrativa é só uma janela. Cada limite aqui é gravado no banco e
lido pelo orquestrador **antes** de cada inferência, então desligar a UI não
afrouxa nada. Três invariantes:

* o orçamento do tenant é sempre um teto para a soma dos usuários;
* bloquear um usuário bloqueia inferência, não leitura de histórico;
* toda alteração é auditada com ator, valor anterior e valor novo.
"""

from __future__ import annotations

from aesa_core.audit import AuditLog
from aesa_core.models import User
from aesa_core.security import Principal
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, require_permission

router = APIRouter(prefix="/admin/governance", tags=["admin", "governance"])


class BudgetOverride(BaseModel):
    """Override por usuário. `None` = usa o default do ambiente."""

    user_day_usd: float | None = Field(default=None, ge=0, le=1000)
    user_month_usd: float | None = Field(default=None, ge=0, le=10_000)
    allowed_models: list[str] | None = None
    blocked: bool | None = None
    reason: str = Field(default="", max_length=200)


def _store(request: Request):
    """Store de governança: Redis (sobrevive a restart) ou memória local."""
    store = getattr(request.app.state, "governance", None)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": {"code": "governance_unavailable", "message": "not ready"}},
        )
    return store


@router.get("")
async def snapshot(
    request: Request,
    principal: Principal = Depends(require_permission("admin:governance")),
    session: AsyncSession = Depends(get_db),
):
    """Visão consolidada: usuários do tenant, limites efetivos e consumo."""
    settings = request.app.state.settings
    store = _store(request)
    users = (
        (
            await session.execute(
                select(User).where(User.tenant_id == principal.tenant_id).order_by(User.email)
            )
        )
        .scalars()
        .all()
    )
    rows = []
    for user in users:
        override = await store.get(principal.tenant_id, user.id)
        usage = await request.app.state.orchestrator.budget.usage(
            tenant_id=principal.tenant_id, user_id=user.id
        )
        day_limit = override.get("user_day_usd", settings.budget_user_usd_day)
        month_limit = override.get("user_month_usd", settings.budget_user_usd_month)
        rows.append(
            {
                "user_id": user.id,
                "email": user.email,
                "role": user.role,
                "blocked": bool(override.get("blocked", False)),
                "allowed_models": override.get("allowed_models") or settings.allowed_models,
                "day_limit_usd": day_limit,
                "month_limit_usd": month_limit,
                "spent_usd": round(usage.spent_usd, 6),
                "reserved_usd": round(usage.reserved_usd, 6),
                "unknown_usd": round(usage.unknown_usd, 6),
                "ratio": round(
                    (usage.spent_usd + usage.reserved_usd) / month_limit if month_limit else 0.0,
                    4,
                ),
            }
        )
    return {
        "tenant_day_limit_usd": settings.budget_tenant_usd_day,
        "tenant_month_limit_usd": settings.budget_tenant_usd_month,
        "alert_thresholds": list(settings.budget_alert_thresholds),
        "users": rows,
    }


@router.put("/users/{user_id}")
async def update_user(
    user_id: str,
    payload: BudgetOverride,
    request: Request,
    principal: Principal = Depends(require_permission("admin:governance")),
    session: AsyncSession = Depends(get_db),
):
    store = _store(request)
    user = (
        await session.execute(
            select(User).where(User.id == user_id, User.tenant_id == principal.tenant_id)
        )
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "user_not_found", "message": user_id}},
        )
    previous = await store.get(principal.tenant_id, user_id)
    changes = {key: value for key, value in payload.model_dump().items() if value is not None}
    await store.update(principal.tenant_id, user_id, changes)
    await AuditLog(session).append(
        tenant_id=principal.tenant_id,
        actor_id=principal.email,
        actor_role=principal.role,
        action="admin.governance.update",
        resource=f"user:{user_id}",
        payload={"before": previous, "after": changes, "reason": payload.reason},
    )
    await session.commit()
    return {
        "ok": True,
        "user_id": user_id,
        "effective": await store.get(principal.tenant_id, user_id),
    }


@router.post("/inference")
async def set_inference_switch(
    request: Request,
    enabled: bool,
    principal: Principal = Depends(require_permission("admin:governance")),
    session: AsyncSession = Depends(get_db),
):
    """Liga/desliga novas inferências reais para o tenant (kill switch)."""
    store = _store(request)
    await store.set_inference_enabled(principal.tenant_id, enabled)
    await AuditLog(session).append(
        tenant_id=principal.tenant_id,
        actor_id=principal.email,
        actor_role=principal.role,
        action="admin.governance.inference",
        resource="tenant",
        decision="allow" if enabled else "deny",
        payload={"enabled": enabled},
    )
    await session.commit()
    return {"ok": True, "inference_enabled": enabled}


@router.get("/state")
async def state(
    request: Request,
    principal: Principal = Depends(require_permission("admin:governance")),
):
    store = _store(request)
    return {
        "inference_enabled": await store.inference_enabled(principal.tenant_id),
        "circuit_breakers": request.app.state.orchestrator.router.circuit_snapshot(),
    }
