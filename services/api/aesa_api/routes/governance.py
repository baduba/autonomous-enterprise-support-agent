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
    allowed_providers: list[str] | None = None
    rpm: int | None = Field(default=None, ge=0, le=10_000)
    tpm: int | None = Field(default=None, ge=0, le=10_000_000)
    max_tokens: int | None = Field(default=None, ge=0, le=10_000_000)
    max_calls: int | None = Field(default=None, ge=0, le=1000)
    max_concurrency: int | None = Field(default=None, ge=0, le=100)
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
                "rpm": override.get("rpm", settings.llm_rpm_model or None),
                "tpm": override.get("tpm", settings.llm_tpm_model or None),
                "max_tokens": override.get("max_tokens", settings.workflow_max_tokens),
                "max_calls": override.get("max_calls", settings.workflow_max_llm_calls),
                "max_concurrency": override.get("max_concurrency", settings.llm_max_concurrency),
                "allowed_providers": override.get("allowed_providers") or [settings.llm_mode],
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
        "disabled_models": sorted(await store.disabled_models(principal.tenant_id)),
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


class ModelToggle(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    disabled: bool = True


@router.put("/models")
async def toggle_model(
    payload: ModelToggle,
    request: Request,
    principal: Principal = Depends(require_permission("admin:governance")),
    session: AsyncSession = Depends(get_db),
):
    """Desabilita um modelo específico para o tenant.

    O orquestrador consulta esta lista antes de cada inferência, então a decisão
    vale mesmo que a interface seja ignorada.
    """
    store = _store(request)
    models = await store.set_model_disabled(principal.tenant_id, payload.model, payload.disabled)
    await AuditLog(session).append(
        tenant_id=principal.tenant_id,
        actor_id=principal.email,
        actor_role=principal.role,
        action="admin.governance.model",
        resource=f"model:{payload.model}",
        decision="deny" if payload.disabled else "allow",
        payload={"disabled": payload.disabled},
    )
    await session.commit()
    return {"ok": True, "disabled_models": sorted(models)}
