from __future__ import annotations

from datetime import UTC, datetime

from aesa_core.models import Approval
from aesa_core.telemetry import PENDING_APPROVALS
from aesa_core.schemas import ApprovalDecisionIn, ApprovalOut
from aesa_core.security import Principal
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, require_permission
from ..tasks import spawn

router = APIRouter(prefix="/approvals", tags=["governance"])


@router.get("", response_model=list[ApprovalOut])
async def list_approvals(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    principal: Principal = Depends(require_permission("approval:read")),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(Approval).where(Approval.tenant_id == principal.tenant_id)
    if status_filter:
        stmt = stmt.where(Approval.status == status_filter)
    rows = (
        (await session.execute(stmt.order_by(Approval.created_at.desc()).limit(limit)))
        .scalars()
        .all()
    )
    return list(rows)


@router.get("/{approval_id}", response_model=ApprovalOut)
async def get_approval(
    approval_id: str,
    principal: Principal = Depends(require_permission("approval:read")),
    session: AsyncSession = Depends(get_db),
):
    approval = await session.get(Approval, approval_id)
    if approval is None or approval.tenant_id != principal.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "approval_not_found", "message": "approval not found"}},
        )
    return approval


@router.post("/{approval_id}/decision", response_model=ApprovalOut)
async def decide(
    approval_id: str,
    body: ApprovalDecisionIn,
    background: BackgroundTasks,
    request: Request,
    principal: Principal = Depends(require_permission("approval:decide")),
    session: AsyncSession = Depends(get_db),
):
    approval = await session.get(Approval, approval_id)
    if approval is None or approval.tenant_id != principal.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "approval_not_found", "message": "approval not found"}},
        )
    if approval.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "approval_not_pending",
                    "message": f"approval is {approval.status}",
                }
            },
        )
    if approval.expires_at <= datetime.now(UTC):
        # Mark it expired (guarded, so only one caller wins) and settle the run as a
        # denial. Leaving it "awaiting_approval" would strand the workflow forever.
        expired = await session.execute(
            update(Approval)
            .where(Approval.id == approval_id, Approval.status == "pending")
            .values(status="expired", decided_at=datetime.now(UTC))
        )
        await session.commit()
        if expired.rowcount == 1:
            PENDING_APPROVALS.dec()
            spawn(
                request.app,
                request.app.state.orchestrator.resume_run(
                    run_id=approval.run_id,
                    approved=False,
                    note="approval expired before the decision",
                    decided_by=principal,
                ),
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "approval_expired",
                    "message": "approval expired before the decision",
                }
            },
        )
    if approval.requested_by == principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "segregation_of_duties",
                    "message": "the requester cannot approve their own action",
                }
            },
        )
    orchestrator = request.app.state.orchestrator
    # Guarded state transition: only the request that flips "pending" to a final
    # state wins, so two concurrent decisions can never both resume the run.
    outcome = "approved" if body.decision == "approved" else "rejected"
    transition = await session.execute(
        update(Approval)
        .where(Approval.id == approval_id, Approval.status == "pending")
        .values(
            status=outcome,
            decided_by=principal.user_id,
            decided_at=datetime.now(UTC),
            decision_note=body.note,
        )
    )
    if transition.rowcount != 1:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": {
                    "code": "approval_not_pending",
                    "message": "approval was already decided",
                }
            },
        )
    await session.commit()  # release the write transaction before the resume runs
    spawn(
        request.app,
        orchestrator.resume_run(
            run_id=approval.run_id,
            approved=body.decision == "approved",
            note=body.note,
            decided_by=principal,
        ),
    )
    await session.refresh(approval)
    return approval
