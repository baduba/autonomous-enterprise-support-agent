from __future__ import annotations

import pytest

pytestmark = pytest.mark.contract


async def test_openapi_is_served_with_core_paths(api):
    response = await api.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    for path in (
        "/api/v1/auth/login",
        "/api/v1/sessions",
        "/api/v1/runs/{run_id}/events",
        "/api/v1/approvals",
        "/api/v1/incidents",
        "/api/v1/audit/verify",
        "/api/v1/metrics/summary",
        "/api/v1/finops/summary",
    ):
        assert path in paths, f"missing {path}"


async def test_error_envelope_is_consistent(api):
    unauthorized = await api.get("/api/v1/sessions")
    assert unauthorized.status_code == 401
    body = unauthorized.json()
    assert set(body) == {"error"}
    assert {"code", "message", "request_id"} <= set(body["error"])

    invalid = await api.post("/api/v1/auth/login", json={"email": "x"})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"


async def test_correlation_header_is_returned(api):
    response = await api.get("/healthz")
    assert "x-request-id" in response.headers
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_sandbox_openapi_contract(sandbox_app):
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(
        transport=ASGITransport(app=sandbox_app), base_url="http://sb"
    ) as client:
        schema = (await client.get("/openapi.json")).json()
    paths = schema["paths"]
    for path in (
        "/v1/identity/users/{email}",
        "/v1/identity/accounts/{username}",
        "/v1/identity/accounts/{username}/unlock",
        "/v1/monitoring/services/{name}",
        "/v1/monitoring/logs",
        "/v1/infra/hosts/{host}/disk",
        "/v1/infra/hosts/{host}/cleanup",
        "/v1/infra/services/{name}/restart",
        "/v1/kb/articles",
        "/v1/desk/tickets",
    ):
        assert path in paths, f"missing sandbox path {path}"


async def test_tool_catalog_exposes_risk_and_roles(api):
    from tests.conftest import login

    headers = await login(api, "carla.souza@acme.example")
    response = await api.get("/api/v1/tools/catalog", headers=headers)
    assert response.status_code == 200
    payload = response.json()
    names = {tool["name"] for tool in payload["tools"]}
    assert {
        "unlock_account",
        "restart_sandbox_service",
        "cleanup_sandbox_disk",
        "verify_action_result",
    } <= names
    risks = payload["risks"]
    assert risks["restart_sandbox_service"] == "high"
    assert risks["get_service_status"] == "read"


async def test_policy_catalog_lists_all_rules(api):
    from tests.conftest import login

    headers = await login(api, "elisa.rocha@acme.example")
    response = await api.get("/api/v1/policies", headers=headers)
    assert response.status_code == 200
    ids = {rule["id"] for rule in response.json()}
    assert {"R-001", "R-003", "R-010", "R-013"} <= ids
