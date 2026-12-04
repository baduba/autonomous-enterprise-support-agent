"""Failure Lab: injeção controlada e as garantias de segurança que a cercam.

O laboratório só existe para demonstração, então o teste mais importante é o
negativo: sem as duas flags, ninguém injeta nada.
"""

from __future__ import annotations

import pytest

from tests.conftest import TEST_PASSWORD, login, start_run, wait_run

SETTLED = {"completed", "escalated", "failed", "blocked"}


async def test_failure_lab_is_disabled_without_the_second_flag(api):
    headers = await login(api, "admin@acme.example")
    response = await api.get("/api/v1/admin/failures", headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "failure_lab_disabled"


async def test_only_admin_can_touch_the_lab(api, app_factory):
    app = await app_factory(demo_faults_enabled=True)
    employee = await login_on(app, "ana.silva@acme.example")
    response = await app.get("/api/v1/admin/failures", headers=employee)
    assert response.status_code in (401, 403)


async def test_employee_cannot_activate_a_fault(app_factory):
    app = await app_factory(demo_faults_enabled=True)
    employee = await login_on(app, "ana.silva@acme.example")
    response = await app.post(
        "/api/v1/admin/failures", json={"mode": "unavailable"}, headers=employee
    )
    assert response.status_code == 403


async def test_admin_can_activate_and_clear_a_fault(app_factory):
    app = await app_factory(demo_faults_enabled=True)
    admin = await login_on(app, "admin@acme.example")
    response = await app.post(
        "/api/v1/admin/failures",
        json={"mode": "slow", "delay_ms": 250, "ttl_seconds": 60},
        headers=admin,
    )
    assert response.status_code == 200
    current = response.json()["current"]
    assert current["mode"] == "slow" and current["active"] is True

    modes = await app.get("/api/v1/admin/failures", headers=admin)
    assert any(item["mode"] == "timeout" for item in modes.json()["modes"])

    cleared = await app.delete("/api/v1/admin/failures", headers=admin)
    assert cleared.json()["current"]["mode"] == ""


async def test_unknown_mode_is_rejected(app_factory):
    app = await app_factory(demo_faults_enabled=True)
    admin = await login_on(app, "admin@acme.example")
    response = await app.post("/api/v1/admin/failures", json={"mode": "explode"}, headers=admin)
    assert response.status_code == 422


async def test_fault_is_audited(app_factory):
    app = await app_factory(demo_faults_enabled=True)
    admin = await login_on(app, "admin@acme.example")
    await app.post("/api/v1/admin/failures", json={"mode": "rate_limit"}, headers=admin)
    audit = await app.get("/api/v1/audit?limit=50", headers=admin)
    actions = [entry["action"] for entry in audit.json()["items"]]
    assert "admin.failure.activate" in actions


@pytest.mark.parametrize("mode", ["unavailable", "rate_limit", "timeout"])
async def test_injected_provider_failure_degrades_and_says_so(app_factory, mode):
    """O run não pode "passar" como se a inferência real tivesse acontecido."""
    app = await app_factory(demo_faults_enabled=True, llm_mode="openai")
    admin = await login_on(app, "admin@acme.example")
    await app.post("/api/v1/admin/failures", json={"mode": mode, "ttl_seconds": 60}, headers=admin)
    headers = await login_on(app, "joao.pereira@acme.example")
    run_id = await start_run(app, headers, "Minha VPN caiu, preciso de ajuda com urgência.")
    detail = await wait_run(app, headers, run_id, states=SETTLED)
    assert detail["run"]["status"] in SETTLED
    events = await app.get(f"/api/v1/runs/{run_id}/events", headers=headers)
    text = events.text
    assert "simulated" in text or "degraded" in text


# --------------------------------------------------------------------------- helpers
async def login_on(app, email: str) -> dict[str, str]:
    response = await app.post(
        "/api/v1/auth/login", json={"email": email, "password": TEST_PASSWORD}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}
