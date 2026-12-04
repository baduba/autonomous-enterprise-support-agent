from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator

from aesa_core.models import Approval, LLMUsage, RunStep, ToolCall, WorkflowRun
from aesa_core.schemas import ApprovalOut, RunOut, StepOut, ToolCallOut
from aesa_core.security import Principal, has_permission
from aesa_core.telemetry import SSE_CONNECTIONS
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, get_principal

# Mapa nó do grafo -> estágio de LLM, para a UI mostrar tokens/custo por nó.
NODE_STAGE = {
    "classify_intent": "classify",
    "assess_severity": "classify",
    "investigate": "investigate",
    "select_action": "plan",
    "resolve_or_escalate": "compose",
}

router = APIRouter(prefix="/runs", tags=["runs"])

FINAL_STATES = {"completed", "escalated", "failed", "blocked"}
# A paused run will not produce another event until a human acts; holding the
# connection open only burns sockets, so the stream closes and the client can
# reconnect with Last-Event-ID when the run resumes.
PAUSED_STATES = {"awaiting_approval", "awaiting_user", "awaiting_human"}


async def _run_or_404(session: AsyncSession, principal: Principal, run_id: str) -> WorkflowRun:
    run = await session.get(WorkflowRun, run_id)
    if run is None or run.tenant_id != principal.tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "run_not_found", "message": "run not found"}},
        )
    if run.user_id != principal.user_id and not has_permission(
        principal.role, "session:read_tenant"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": {"code": "forbidden", "message": "run belongs to another user"}},
        )
    return run


@router.get("/{run_id}")
async def get_run(
    run_id: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    run = await _run_or_404(session, principal, run_id)
    steps = (
        (
            await session.execute(
                select(RunStep).where(RunStep.run_id == run.id).order_by(RunStep.seq)
            )
        )
        .scalars()
        .all()
    )
    calls = (
        (
            await session.execute(
                select(ToolCall).where(ToolCall.run_id == run.id).order_by(ToolCall.started_at)
            )
        )
        .scalars()
        .all()
    )
    approvals = (
        (
            await session.execute(
                select(Approval).where(Approval.run_id == run.id).order_by(Approval.created_at)
            )
        )
        .scalars()
        .all()
    )
    usage_rows = (
        await session.execute(
            select(
                LLMUsage.stage,
                func.count(LLMUsage.id),
                func.coalesce(func.sum(LLMUsage.prompt_tokens), 0),
                func.coalesce(func.sum(LLMUsage.completion_tokens), 0),
                func.coalesce(func.sum(LLMUsage.cost_usd), 0.0),
                func.min(LLMUsage.model),
            )
            .where(LLMUsage.run_id == run.id)
            .group_by(LLMUsage.stage)
        )
    ).all()
    usage_by_stage = {
        str(stage): {
            "calls": int(count),
            "prompt_tokens": int(prompt),
            "completion_tokens": int(completion),
            "tokens": int(prompt) + int(completion),
            # `simulated` diz se aquele estágio usou provider simulado: a UI precisa
            # rotular isso em vez de apresentar como inferência real.
            "cost_usd": float(cost),
            "model": model,
        }
        for stage, count, prompt, completion, cost, model in usage_rows
    }
    return {
        "run": RunOut.model_validate(run),
        "steps": [StepOut.model_validate(step) for step in steps],
        "tool_calls": [ToolCallOut.model_validate(call) for call in calls],
        "approvals": [ApprovalOut.model_validate(a) for a in approvals],
        # Usado pela visualização nó a nó: tokens/custo por estágio do run.
        "usage_by_stage": usage_by_stage,
        "stage_of_node": dict(NODE_STAGE),
    }


@router.get("/{run_id}/steps", response_model=list[StepOut])
async def get_steps(
    run_id: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    run = await _run_or_404(session, principal, run_id)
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


@router.get("/{run_id}/tool-calls", response_model=list[ToolCallOut])
async def get_tool_calls(
    run_id: str,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
):
    run = await _run_or_404(session, principal, run_id)
    rows = (
        (
            await session.execute(
                select(ToolCall).where(ToolCall.run_id == run.id).order_by(ToolCall.started_at)
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


def _format_sse(event) -> str:
    payload = json.dumps(event.data, default=str, ensure_ascii=False)
    return f"id: {event.seq}\nevent: {event.type}\ndata: {payload}\n\n"


@router.get("/{run_id}/events")
async def stream_events(
    run_id: str,
    request: Request,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_db),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    after: int = Query(default=0, ge=0),
):
    run = await _run_or_404(session, principal, run_id)
    bus = request.app.state.event_bus
    start_seq = after
    if last_event_id:
        with contextlib.suppress(ValueError):
            start_seq = max(start_seq, int(last_event_id))

    async def generator() -> AsyncIterator[str]:
        yield "retry: 2000\n\n"
        cursor = start_seq
        idle_cycles = 0
        SSE_CONNECTIONS.inc()
        try:
            while True:
                if await request.is_disconnected():
                    return
                emitted = False
                async for event in bus.subscribe(run.id, cursor):
                    emitted = True
                    cursor = event.seq
                    yield _format_sse(event)
                    if event.type in {"run.completed", "run.failed"}:
                        return
                async with request.app.state.db.session() as check:
                    current = await check.get(WorkflowRun, run.id)
                if (
                    current is not None
                    and current.status in FINAL_STATES | PAUSED_STATES
                    and (not emitted or current.status in PAUSED_STATES)
                ):
                    return
                idle_cycles += 1
                if idle_cycles > 150:  # ~5 minutos de keepalive
                    return
                yield ": keepalive\n\n"
                await asyncio.sleep(2)
        finally:
            # Fecha junto com o stream: métrica de conexões abertas precisa refletir
            # desconexão do cliente, não só o fim do run.
            SSE_CONNECTIONS.dec()

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
