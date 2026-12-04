"""Governança de IA: os limites valem no backend, não na interface.

O teste central é o de bloqueio: alterar o orçamento pela API administrativa e
observar o bloqueio acontecendo na próxima inferência, sem que o cliente saiba de
nada. Também cobre o kill switch do tenant e o override de modelos.
"""

from __future__ import annotations

import pytest

from tests.conftest import login, start_run, wait_run

SETTLED = {"completed", "escalated", "failed", "blocked"}


async def test_snapshot_lists_users_with_limits_and_usage(api):
    headers = await login(api, "admin@acme.example")
    response = await api.get("/api/v1/admin/governance", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["users"], "precisa listar usuários do tenant"
    sample = body["users"][0]
    for field in ("email", "day_limit_usd", "month_limit_usd", "spent_usd", "ratio"):
        assert field in sample
    assert body["alert_thresholds"] == [50, 80, 90, 100]


async def test_non_admin_cannot_read_or_change_governance(api):
    employee = await login(api, "ana.silva@acme.example")
    assert (await api.get("/api/v1/admin/governance", headers=employee)).status_code == 403
    me = (await api.get("/api/v1/auth/me", headers=employee)).json()
    response = await api.put(
        f"/api/v1/admin/governance/users/{me['user_id']}",
        headers=employee,
        json={"user_month_usd": 999},
    )
    assert response.status_code == 403


async def test_budget_override_blocks_the_next_inference(api):
    """Orçamento zerado na API administrativa → próxima inferência é barrada."""
    admin = await login(api, "admin@acme.example")
    employee = await login(api, "joao.pereira@acme.example")
    me = (await api.get("/api/v1/auth/me", headers=employee)).json()

    updated = await api.put(
        f"/api/v1/admin/governance/users/{me['user_id']}",
        headers=admin,
        json={"user_month_usd": 0.000001, "user_day_usd": 0.000001, "reason": "teste de bloqueio"},
    )
    assert updated.status_code == 200
    assert updated.json()["effective"]["user_month_usd"] == pytest.approx(0.000001)

    run_id = await start_run(api, employee, "A VPN caiu e não consigo trabalhar.")
    detail = await wait_run(api, employee, run_id, states=SETTLED)
    assert detail["run"]["status"] in SETTLED
    # A política é degradação controlada, não erro: o atendimento continua com o
    # provider simulado e o run declara isso em vez de fingir inferência real.
    events = await api.get(f"/api/v1/runs/{run_id}/events", headers=employee)
    assert "degraded" in events.text or "simulated" in events.text
    metrics = await api.get("/metrics")
    assert 'aesa_limit_blocks_total{scope="budget"}' in metrics.text


async def test_blocking_a_user_denies_inference_with_a_clear_error(api):
    admin = await login(api, "admin@acme.example")
    employee = await login(api, "bruno.costa@acme.example")
    me = (await api.get("/api/v1/auth/me", headers=employee)).json()

    await api.put(
        f"/api/v1/admin/governance/users/{me['user_id']}",
        headers=admin,
        json={"blocked": True, "reason": "abuso de consumo"},
    )
    run_id = await start_run(api, employee, "Preciso redefinir minha senha.")
    detail = await wait_run(api, employee, run_id, states=SETTLED)
    assert detail["run"]["status"] in {"failed", "blocked"}
    assert any(
        "blocked" in (step.get("summary") or "").lower()
        for step in detail["steps"]
        if step["status"] == "error"
    )


async def test_kill_switch_degrades_instead_of_silently_failing(api):
    admin = await login(api, "admin@acme.example")
    await api.post("/api/v1/admin/governance/inference", headers=admin, params={"enabled": False})
    state = await api.get("/api/v1/admin/governance/state", headers=admin)
    assert state.json()["inference_enabled"] is False

    employee = await login(api, "ana.silva@acme.example")
    run_id = await start_run(api, employee, "Minha conta está bloqueada.")
    detail = await wait_run(api, employee, run_id, states=SETTLED)
    assert detail["run"]["status"] in SETTLED
    # Degradação controlada: o run segue, mas tudo é marcado como simulado.
    events = await api.get(f"/api/v1/runs/{run_id}/events", headers=employee)
    assert "degraded" in events.text or "simulated" in events.text

    await api.post("/api/v1/admin/governance/inference", headers=admin, params={"enabled": True})


async def test_governance_change_is_audited(api):
    admin = await login(api, "admin@acme.example")
    users = (await api.get("/api/v1/admin/governance", headers=admin)).json()["users"]
    target = next(user for user in users if user["email"] == "ana.silva@acme.example")
    await api.put(
        f"/api/v1/admin/governance/users/{target['user_id']}",
        headers=admin,
        json={"user_day_usd": 0.5, "reason": "redução temporária"},
    )
    audit = await api.get("/api/v1/audit", headers=admin)
    assert "admin.governance.update" in [entry["action"] for entry in audit.json()["items"]]


async def test_disabled_model_blocks_the_inference_with_a_clear_reason(app_factory):
    """Modelo desabilitado pelo admin barra a chamada antes de gastar token."""
    app = await app_factory(llm_allowed_models="openai/gpt-4o-mini,anthropic/x", llm_mode="openai")
    admin = await login(app, "admin@acme.example")
    employee = await login(app, "joao.pereira@acme.example")

    for model in ("openai/gpt-4o-mini", "anthropic/x"):
        response = await app.put(
            "/api/v1/admin/governance/models",
            headers=admin,
            json={"model": model, "disabled": True},
        )
        assert response.status_code == 200
    listed = await app.get("/api/v1/admin/governance", headers=admin)
    assert len(listed.json()["disabled_models"]) == 2

    run_id = await start_run(app, employee, "Minha VPN caiu e não consigo acessar o ERP.")
    detail = await wait_run(app, employee, run_id, states=SETTLED)
    assert detail["run"]["status"] in {"failed", "blocked"}
    assert any(
        "model_disabled" in (step.get("summary") or "")
        or "desabilitado" in (step.get("summary") or "")
        for step in detail["steps"]
        if step["status"] == "error"
    )
    metrics = await app.get("/metrics")
    assert 'aesa_limit_blocks_total{scope="model_disabled"}' in metrics.text
