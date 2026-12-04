"""Failure Lab: injeção de falhas controlada, exclusiva do ambiente de demo.

Regras de segurança implementadas aqui:

* Só existe com `AESA_DEMO_MODE=1` **e** `AESA_DEMO_FAULTS=1`. Fora disso o
  endpoint responde 403 — não há como ligar isso em produção por acidente.
* O perfil é por tenant e tem TTL. Um tenant não consegue degradar outro.
* Cada acionamento é auditado com o ator e o modo, porque "quem derrubou a demo"
  também é uma pergunta operacional.
* A falha injetada é sempre marcada como simulada; nunca vira evidência real.
"""

from __future__ import annotations

from aesa_core.audit import AuditLog
from aesa_core.faults import FAULT_MODES, FaultProfile
from aesa_core.security import Principal
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, require_permission

router = APIRouter(prefix="/admin/failures", tags=["admin", "failure-lab"])


class FaultRequest(BaseModel):
    mode: str = Field(description="Um dos modos listados em GET /admin/failures")
    delay_ms: int = Field(default=0, ge=0, le=60_000)
    ttl_seconds: int = Field(default=900, ge=30, le=3600)


class FaultState(BaseModel):
    active: bool
    mode: str
    delay_ms: int
    expires_at: float


def _require_lab(request: Request) -> None:
    settings = request.app.state.settings
    if not (settings.demo_mode and settings.demo_faults_enabled):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "failure_lab_disabled",
                    "message": "Failure Lab requires AESA_DEMO_MODE=1 and AESA_DEMO_FAULTS=1",
                }
            },
        )


def _injector(request: Request):
    injector = getattr(request.app.state, "faults", None)
    if injector is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error": {"code": "faults_unavailable", "message": "injector not ready"}},
        )
    return injector


@router.get("")
async def list_modes(
    request: Request,
    principal: Principal = Depends(require_permission("admin:failures")),
):
    """Modos disponíveis e o estado atual do tenant do administrador."""
    _require_lab(request)
    injector = _injector(request)
    profile = await injector.load(principal.tenant_id)
    return {
        "modes": [{"mode": key, "description": value} for key, value in FAULT_MODES.items()],
        "current": profile.as_dict(),
    }


@router.post("")
async def activate(
    payload: FaultRequest,
    request: Request,
    principal: Principal = Depends(require_permission("admin:failures")),
    session: AsyncSession = Depends(get_db),
):
    _require_lab(request)
    if payload.mode not in FAULT_MODES and payload.mode != "":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "error": {
                    "code": "unknown_mode",
                    "message": f"modo inválido: {payload.mode}",
                    "allowed": sorted(FAULT_MODES),
                }
            },
        )
    injector = _injector(request)
    profile = FaultProfile(
        mode=payload.mode,
        delay_ms=payload.delay_ms,
        created_by=principal.email,
    )
    await injector.set(principal.tenant_id, profile, payload.ttl_seconds)
    await AuditLog(session).append(
        tenant_id=principal.tenant_id,
        actor_id=principal.email,
        actor_role=principal.role,
        action="admin.failure.activate",
        resource=f"fault:{payload.mode}",
        payload={"mode": payload.mode, "delay_ms": payload.delay_ms, "ttl": payload.ttl_seconds},
    )
    await session.commit()
    return {"ok": True, "current": (await injector.load(principal.tenant_id)).as_dict()}


@router.delete("")
async def deactivate(
    request: Request,
    principal: Principal = Depends(require_permission("admin:failures")),
    session: AsyncSession = Depends(get_db),
):
    _require_lab(request)
    injector = _injector(request)
    await injector.clear(principal.tenant_id)
    await AuditLog(session).append(
        tenant_id=principal.tenant_id,
        actor_id=principal.email,
        actor_role=principal.role,
        action="admin.failure.clear",
        resource="fault",
    )
    await session.commit()
    return {"ok": True, "current": FaultProfile().as_dict()}
