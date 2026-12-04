"""Cada campo configurável da interface precisa de um efeito verificável.

Um campo que só pode ser salvo não é governança: é formulário. Estes testes
provam o enforcement no caminho quente da inferência, não na API de escrita.
"""

from __future__ import annotations

import pytest
from aesa_agent.orchestrator import AgentOrchestrator
from aesa_core.config import Settings
from aesa_core.distributed import BudgetLimits, LimitExceeded
from aesa_core.governance import GovernanceStore


def _orchestrator(**overrides) -> AgentOrchestrator:
    settings = Settings(
        env="test",
        demo_mode=True,
        llm_mode="simulated",
        database_url="sqlite+aiosqlite://",
        sandbox_database_url="sqlite+aiosqlite://",
        search_backend="memory",
        **overrides,
    )
    return AgentOrchestrator(
        settings=settings, db=None, event_bus=None, search_index=None, router=None
    )


async def test_blocked_user_is_denied_before_spending_tokens():
    orchestrator = _orchestrator()
    orchestrator.governance = GovernanceStore()
    await orchestrator.governance.update("t", "u", {"blocked": True})
    with pytest.raises(LimitExceeded) as exc:
        await orchestrator._check_governance("t", "u")
    assert exc.value.scope == "user_blocked"


async def test_kill_switch_degrades_instead_of_denying():
    orchestrator = _orchestrator()
    orchestrator.governance = GovernanceStore()
    await orchestrator.governance.set_inference_enabled("t", False)
    # True significa "degrade para simulado", não "negue".
    assert await orchestrator._check_governance("t", "u") is True


async def test_governance_failure_is_fail_closed_by_default():
    class Broken:
        async def get(self, *_args, **_kwargs):
            raise RuntimeError("redis down")

        async def disabled_models(self, *_args, **_kwargs):
            raise RuntimeError("redis down")

    orchestrator = _orchestrator(governance_fail_closed=True)
    orchestrator.governance = Broken()
    with pytest.raises(LimitExceeded) as exc:
        await orchestrator._check_governance("t", "u")
    assert exc.value.scope == "governance_unavailable"
    with pytest.raises(LimitExceeded) as exc2:
        await orchestrator._disabled_models("t")
    assert exc2.value.scope == "governance_unavailable"


async def test_governance_failure_can_be_configured_open_for_demo():
    class Broken:
        async def get(self, *_args, **_kwargs):
            raise RuntimeError("redis down")

        async def disabled_models(self, *_args, **_kwargs):
            raise RuntimeError("redis down")

        async def inference_enabled(self, *_args, **_kwargs):
            raise RuntimeError("redis down")

    orchestrator = _orchestrator(governance_fail_closed=False)
    orchestrator.governance = Broken()
    assert await orchestrator._check_governance("t", "u") is False
    assert await orchestrator._disabled_models("t") == set()


async def test_user_override_changes_effective_budget_limits():
    orchestrator = _orchestrator(budget_user_usd_day=1.0, budget_user_usd_month=5.0)
    orchestrator.governance = GovernanceStore()
    await orchestrator.governance.update("t", "u", {"user_day_usd": 0.25, "user_month_usd": 0.5})
    limits = await orchestrator._effective_limits("t", "u")
    assert limits == BudgetLimits(
        user_day_usd=0.25,
        user_month_usd=0.5,
        tenant_day_usd=orchestrator.settings.budget_tenant_usd_day,
        tenant_month_usd=orchestrator.settings.budget_tenant_usd_month,
    )


async def test_expired_override_stops_being_applied():
    store = GovernanceStore()
    await store.update("t", "u", {"blocked": True}, ttl_seconds=60)
    assert (await store.get("t", "u"))["blocked"] is True
    # Simula o relógio passando do prazo sem esperar 60s.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("aesa_core.governance.time.time", lambda: 10**12)
        assert await store.get("t", "u") == {}


async def test_disabled_model_list_is_per_tenant():
    store = GovernanceStore()
    await store.set_model_disabled("t1", "model-a", True)
    assert await store.disabled_models("t1") == {"model-a"}
    assert await store.disabled_models("t2") == set()


async def test_token_estimate_uses_the_configured_output_ceiling():
    orchestrator = _orchestrator(llm_max_output_tokens=123)

    class Ctx:
        def __init__(self) -> None:
            self.user_message = "x" * 400
            self.stage = "classify"
            self.role = "employee"
            self.locale = "pt-BR"
            self.intent_hint = None
            self.severity_hint = None
            self.evidence = []
            self.observations = []
            self.allowed_tools = []
            self.tool_schemas = {}
            self.locale_notes = []
            self.policy_notes = []
            self.history = []
            self.optimise = False
            self.tenant_id = "t"

    estimate = orchestrator._estimate_tokens(Ctx())
    assert estimate >= 123, "o teto de saída configurado precisa entrar na reserva"
