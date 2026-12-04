from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import Settings
from .models import LLMUsage

# USD per 1M tokens (input, output). Update when provider pricing changes.
PRICE_TABLE: dict[str, tuple[float, float]] = {
    "openai/gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-4o": (2.50, 10.00),
    "openai/gpt-4.1-mini": (0.40, 1.60),
    "anthropic/claude-3-5-haiku-latest": (0.80, 4.00),
    "anthropic/claude-3-5-sonnet-latest": (3.00, 15.00),
    "anthropic/claude-sonnet-4": (3.00, 15.00),
    "gemini/gemini-2.0-flash": (0.10, 0.40),
    "gemini/gemini-1.5-pro": (1.25, 5.00),
    "simulated/deterministic": (0.0, 0.0),
}


def compute_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    input_price, output_price = PRICE_TABLE.get(model, (0.0, 0.0))
    return round(
        (prompt_tokens / 1_000_000) * input_price + (completion_tokens / 1_000_000) * output_price,
        8,
    )


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def spend_usd(
    session: AsyncSession,
    *,
    tenant_id: str,
    user_id: str | None = None,
    since: datetime | None = None,
) -> float:
    stmt = select(func.coalesce(func.sum(LLMUsage.cost_usd), 0.0)).where(
        LLMUsage.tenant_id == tenant_id, LLMUsage.created_at >= (since or month_start())
    )
    if user_id:
        stmt = stmt.where(LLMUsage.user_id == user_id)
    return float((await session.execute(stmt)).scalar_one())


async def session_tokens(session: AsyncSession, *, session_id: str) -> int:
    total = (
        await session.execute(
            select(
                func.coalesce(func.sum(LLMUsage.prompt_tokens + LLMUsage.completion_tokens), 0)
            ).where(LLMUsage.session_id == session_id)
        )
    ).scalar_one()
    return int(total)


async def budget_snapshot(
    session: AsyncSession,
    settings: Settings,
    *,
    tenant_id: str,
    user_id: str,
    session_id: str | None = None,
) -> dict[str, Any]:
    tenant_spend = await spend_usd(session, tenant_id=tenant_id)
    user_spend = await spend_usd(session, tenant_id=tenant_id, user_id=user_id)
    user_ratio = (
        user_spend / settings.budget_user_usd_month if settings.budget_user_usd_month else 0
    )
    tenant_ratio = (
        tenant_spend / settings.budget_tenant_usd_month if settings.budget_tenant_usd_month else 0
    )
    soft_alert = max(user_ratio, tenant_ratio) >= settings.budget_soft_ratio
    tokens_used = await session_tokens(session, session_id=session_id) if session_id else 0
    quota_exceeded = bool(
        settings.session_token_quota and tokens_used >= settings.session_token_quota
    )
    return {
        "tenant_spend_usd": round(tenant_spend, 4),
        "user_spend_usd": round(user_spend, 4),
        "tenant_limit_usd": settings.budget_tenant_usd_month,
        "user_limit_usd": settings.budget_user_usd_month,
        "tenant_remaining_usd": round(settings.budget_tenant_usd_month - tenant_spend, 4),
        "user_remaining_usd": round(settings.budget_user_usd_month - user_spend, 4),
        "soft_alert": soft_alert,
        "tokens_used_in_session": tokens_used,
        "token_quota": settings.session_token_quota,
        "quota_exceeded": quota_exceeded,
        # Hard stop for *billable* providers: the router degrades to the
        # deterministic provider and records why.
        "exceeded": user_spend >= settings.budget_user_usd_month
        or tenant_spend >= settings.budget_tenant_usd_month
        or quota_exceeded,
    }


def financial_impact(
    settings: Settings,
    *,
    sessions_total: int,
    autonomous_resolutions: int,
    inference_cost_usd: float,
    escalations: int,
    supervision_minutes: float = 0.0,
) -> dict[str, Any]:
    """Return the split between measured values and documented projections.

    ``estimated`` values are projections under explicit assumptions; they are never
    presented as realised savings.
    """
    resolution_rate = autonomous_resolutions / sessions_total if sessions_total else 0.0
    human_cost_avoided = autonomous_resolutions * settings.cost_human_ticket_usd
    supervision_cost = (supervision_minutes / 60) * 45.0 + escalations * supervision_minutes * 0
    infra_cost = sessions_total * settings.infra_cost_per_session_usd
    net_estimated = human_cost_avoided - inference_cost_usd - infra_cost - supervision_cost
    return {
        "measured": {
            "sessions": sessions_total,
            "autonomous_resolutions": autonomous_resolutions,
            "autonomous_resolution_rate": round(resolution_rate, 4),
            "inference_cost_usd": round(inference_cost_usd, 4),
            "escalations": escalations,
        },
        "assumptions": {
            "human_ticket_cost_usd": settings.cost_human_ticket_usd,
            "human_resolution_minutes": settings.cost_human_minutes,
            "infra_cost_per_session_usd": settings.infra_cost_per_session_usd,
            "supervisor_hourly_usd": 45.0,
            "usd_brl": settings.usd_brl,
        },
        "estimated": {
            "human_cost_avoided_usd": round(human_cost_avoided, 2),
            "infrastructure_cost_usd": round(infra_cost, 4),
            "supervision_cost_usd": round(supervision_cost, 2),
            "net_savings_usd": round(net_estimated, 2),
            "net_savings_brl": round(net_estimated * settings.usd_brl, 2),
        },
        "disclaimer": (
            "Estimated values are projections under the listed assumptions, not audited "
            "financial results."
        ),
    }
