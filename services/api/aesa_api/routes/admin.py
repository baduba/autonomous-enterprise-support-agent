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
