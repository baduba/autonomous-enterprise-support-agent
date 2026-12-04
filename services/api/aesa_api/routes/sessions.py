from __future__ import annotations

import uuid
from datetime import UTC, datetime

from aesa_core.models import ChatSession, Message, RunStep, WorkflowRun
from aesa_core.schemas import (
    ChatAccepted,
    MessageIn,
    MessageOut,
    Page,
    SessionIn,
    SessionOut,
    StepOut,
)
from aesa_core.security import Principal, has_permission
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, get_principal
from ..tasks import spawn

router = APIRouter(prefix="/sessions", tags=["sessions"])


async def _owned_session(
    session: AsyncSession, principal: Principal, session_id: str
) -> ChatSession:
    chat = await session.get(ChatSession, session_id)
    if chat is None or chat.tenant_id != principal.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "session_not_found", "message": "session not found"}},
        )
    if chat.user_id != principal.user_id and not has_permission(
        principal.role, "session:read_tenant"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": {"code": "forbidden", "message": "session belongs to another user"}},
        )
    return chat


@router.post("", response_model=SessionOut, status_code=status.HTTP_201_CREATED)
async def create_session(
    body: SessionIn,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    chat = ChatSession(
        tenant_id=principal.tenant_id,
        user_id=principal.user_id,
        title=body.title or "Nova sessão",
        scenario=body.scenario,
    )
    session.add(chat)
    await session.commit()
    return chat


@router.get("", response_model=Page[SessionOut])
async def list_sessions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(ChatSession).where(ChatSession.tenant_id == principal.tenant_id)
    if not has_permission(principal.role, "session:read_tenant"):
        stmt = stmt.where(ChatSession.user_id == principal.user_id)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    rows = (
        (
            await session.execute(
                stmt.order_by(ChatSession.created_at.desc()).limit(limit).offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return Page[SessionOut](items=list(rows), total=total, limit=limit, offset=offset)


@router.get("/{session_id}")
async def get_session_detail(
    session_id: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    chat = await _owned_session(session, principal, session_id)
    messages = (
        (
            await session.execute(
                select(Message).where(Message.session_id == chat.id).order_by(Message.created_at)
            )
        )
        .scalars()
        .all()
    )
    runs = (
        (
            await session.execute(
                select(WorkflowRun)
                .where(WorkflowRun.session_id == chat.id)
                .order_by(WorkflowRun.started_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return {
        "session": SessionOut.model_validate(chat),
        "messages": [MessageOut.model_validate(m) for m in messages],
        "runs": [
            {
                "id": run.id,
                "status": run.status,
                "scenario": run.scenario,
                "current_node": run.current_node,
                "started_at": run.started_at,
                "finished_at": run.finished_at,
                "trace_id": run.trace_id,
                "state": {
                    "intent": (run.state or {}).get("intent"),
                    "severity": (run.state or {}).get("severity"),
                    "policy_decision": (run.state or {}).get("policy_decision"),
                    "outcome": (run.state or {}).get("outcome"),
                    "approval_id": (run.state or {}).get("approval_id"),
                },
            }
            for run in runs
        ],
    }


@router.post(
    "/{session_id}/messages", response_model=ChatAccepted, status_code=status.HTTP_202_ACCEPTED
)
async def post_message(
    session_id: str,
    body: MessageIn,
    background: BackgroundTasks,
    request: Request,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    chat = await _owned_session(session, principal, session_id)
    if chat.status != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": {"code": "session_closed", "message": "session is closed"}},
        )
    settings = request.app.state.settings
    if body.fault and not settings.demo_mode and not has_permission(principal.role, "admin:reset"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error": {
                    "code": "fault_injection_disabled",
                    "message": "fault injection is demo-only",
                }
            },
        )
    if chat.title in {"Nova sessão", "New session"}:
        chat.title = body.content[:120]

    message = Message(
        session_id=chat.id,
        tenant_id=principal.tenant_id,
        role="user",
        content=body.content,
        meta={"fault": body.fault} if body.fault else {},
    )
    session.add(message)
    await session.commit()

    run = WorkflowRun(
        tenant_id=principal.tenant_id,
        session_id=chat.id,
        user_id=principal.user_id,
        status="queued",
        queued_at=datetime.now(UTC),
        current_node="queued",
        scenario=body.scenario or chat.scenario,
        trace_id=uuid.uuid4().hex,
        state={"fault_mode": body.fault} if body.fault else {},
    )
    session.add(run)
    message.run_id = run.id
    if body.scenario:
        chat.scenario = body.scenario
    await session.commit()

    orchestrator = request.app.state.orchestrator
    if settings.run_dispatch == "queue":
        # Backpressure: the queue is the buffer, and an unbounded buffer is just a
        # slower outage. Refuse new work early with a retry hint.
        queued = (
            await session.execute(
                text("SELECT count(*) FROM workflow_runs WHERE status = 'queued'")
            )
        ).scalar_one()
        if int(queued) >= settings.max_queue_depth:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error": {
                        "code": "queue_saturated",
                        "message": "run queue is at capacity, retry shortly",
                        "details": {"queued": int(queued), "limit": settings.max_queue_depth},
                    }
                },
                headers={"Retry-After": "5"},
            )
    if settings.run_dispatch == "queue" and request.app.state.redis is not None:
        # Wake-up signal only: the durable queue is `workflow_runs.status='queued'`.
        # The list is bounded so it can never grow without limit (it did: 1075
        # stale ids were sitting there while the real queue was empty).
        pipe = request.app.state.redis.pipeline()
        pipe.rpush("aesa:runs", run.id)
        pipe.ltrim("aesa:runs", -1000, -1)
        pipe.expire("aesa:runs", 3600)
        await pipe.execute()
    else:
        spawn(request.app, orchestrator.start_run(run.id))
    return ChatAccepted(run_id=run.id, session_id=chat.id, message_id=message.id, status=run.status)


@router.get("/{session_id}/steps", response_model=list[StepOut])
async def session_steps(
    session_id: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    chat = await _owned_session(session, principal, session_id)
    run = (
        await session.execute(
            select(WorkflowRun)
            .where(WorkflowRun.session_id == chat.id)
            .order_by(WorkflowRun.started_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if run is None:
        return []
    rows = (
        (
            await session.execute(
                select(RunStep).where(RunStep.run_id == run.id).order_by(RunStep.seq)
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


@router.post("/{session_id}/close", response_model=SessionOut)
async def close_session(
    session_id: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    chat = await _owned_session(session, principal, session_id)
    chat.status = "closed"
    await session.commit()
    return chat
