from __future__ import annotations

from aesa_agent.tools.client import SandboxClient
from aesa_core.audit import AuditLog
from aesa_core.models import (
    Approval,
    ChatSession,
    Incident,
    Message,
    RunStep,
    ToolCall,
    WorkflowRun,
)
from aesa_core.security import Principal
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, require_permission
from ..seed import mirror_tickets

router = APIRouter(prefix="/admin", tags=["admin"])


@router.post("/demo/reset")
async def reset_demo(
    request: Request,
    principal: Principal = Depends(require_permission("admin:reset")),
    session: AsyncSession = Depends(get_db),
):
    settings = request.app.state.settings
    if not settings.demo_mode:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "demo_disabled",
                    "message": "reset is only available in demo mode",
                }
            },
        )
    client = SandboxClient(
        settings.sandbox_base_url,
        settings.sandbox_service_token,
        tenant_id=principal.tenant_id,
        actor=principal.email,
        role="admin",
        timeout=settings.sandbox_timeout_seconds,
    )
    try:
        await client.post("/v1/admin/reset")
    finally:
        await client.aclose()

    # Spend history and the audit chain are *history*, not state: deleting them to
    # make the dashboard look clean after a reset would defeat the point of FinOps.
    for model in (
        ToolCall,
        RunStep,
        Approval,
        WorkflowRun,
        Message,
        ChatSession,
        Incident,
    ):
        await session.execute(delete(model).where(model.tenant_id == principal.tenant_id))
    await session.commit()
    mirrored = await mirror_tickets(session, settings)
    await AuditLog(session).append(
        tenant_id=principal.tenant_id,
        action="admin.demo_reset",
        actor_id=principal.user_id,
        actor_role=principal.role,
        resource="demo",
        decision="allow",
        payload={"mirrored_tickets": mirrored},
    )
    bus = request.app.state.event_bus
    if hasattr(bus, "clear"):
        bus.clear()
    return {"reset": True, "tickets_mirrored": mirrored}


@router.get("/dlq")
async def list_dlq(
    request: Request,
    principal: Principal = Depends(require_permission("admin:governance")),
):
    """Itens na dead-letter queue do tenant do administrador."""
    items = await request.app.state.orchestrator.dlq.items()
    mine = [item for item in items if item.get("tenant_id") == principal.tenant_id]
    return {"total": len(mine), "items": mine}


@router.post("/dlq/{run_id}/reprocess")
async def reprocess_dlq_item(
    run_id: str,
    request: Request,
    principal: Principal = Depends(require_permission("admin:governance")),
    session: AsyncSession = Depends(get_db),
):
    """Devolve um item da DLQ para a fila, com auditoria.

    Só reprocessa o que está na DLQ **e** pertence ao tenant do administrador.
    Como a execução é idempotente por (run, tool, args), reprocessar não repete
    uma mutação já aplicada — essa é a razão de a operação ser segura.
    """
    orchestrator = request.app.state.orchestrator
    items = await orchestrator.dlq.items()
    target = next(
        (
            item
            for item in items
            if item.get("run_id") == run_id and item.get("tenant_id") == principal.tenant_id
        ),
        None,
    )
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "dlq_item_not_found", "message": run_id}},
        )
    run = await session.get(WorkflowRun, run_id)
    if run is None or run.tenant_id != principal.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "run_not_found", "message": run_id}},
        )
    run.status = "queued"
    run.error = None
    run.finished_at = None
    run.state = {**(run.state or {}), "attempts": 0, "dlq_reprocessed_by": principal.email}
    session.add(run)
    await session.flush()
    removed = await orchestrator.dlq.remove(run_id)
    await AuditLog(session).append(
        tenant_id=principal.tenant_id,
        actor_id=principal.email,
        actor_role=principal.role,
        action="admin.dlq.reprocess",
        resource=run_id,
        payload={"reason": target.get("reason"), "attempts": target.get("attempts")},
    )
    await session.commit()
    redis = getattr(request.app.state, "redis", None)
    dispatched = False
    if getattr(request.app.state.settings, "run_dispatch", "inline") == "queue":
        if redis is not None:
            pipe = redis.pipeline()
            pipe.rpush("aesa:runs", run_id)
            pipe.ltrim("aesa:runs", -1000, -1)
            pipe.expire("aesa:runs", 3600)
            await pipe.execute()
            dispatched = True
    else:
        from ..tasks import spawn

        spawn(request.app, orchestrator.start_run(run_id))
        dispatched = True
    return {
        "ok": True,
        "run_id": run_id,
        "removed_from_dlq": removed,
        "dispatched": dispatched,
    }
