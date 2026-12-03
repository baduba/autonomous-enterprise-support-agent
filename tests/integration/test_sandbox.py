from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient


def headers(role: str = "support_agent", actor: str = "bruno.costa", tenant: str = "tenant-acme"):
    return {
        "Authorization": "Bearer test-service-token",
        "X-Tenant": tenant,
        "X-Actor": actor,
        "X-Actor-Role": role,
    }


@pytest.fixture
async def sandbox(sandbox_app):
    transport = ASGITransport(app=sandbox_app)
    async with AsyncClient(transport=transport, base_url="http://sandbox", timeout=20) as client:
        yield client


async def test_unlock_changes_state_and_is_idempotent(sandbox):
    before = await sandbox.get("/v1/identity/accounts/ana.silva", headers=headers())
    assert before.json()["status"] == "locked"
    body = {"reason": "identity verified", "requested_by": "bruno.costa@acme.example"}
    first = await sandbox.post(
        "/v1/identity/accounts/ana.silva/unlock",
        headers=headers(),
        json=body,
    )
    assert first.status_code == 200
    assert first.json()["status"] == "active"
    # same idempotency key must return the original response, not re-execute
    details = await sandbox.get("/v1/identity/accounts/ana.silva", headers=headers())
    assert details.json()["unlock_count"] == 1
    replay = await sandbox.post(
        "/v1/identity/accounts/ana.silva/unlock",
        headers={**headers(), "Idempotency-Key": "unlock-ana-1"},
        json=body,
    )
    second = await sandbox.post(
        "/v1/identity/accounts/ana.silva/unlock",
        headers={**headers(), "Idempotency-Key": "unlock-ana-1"},
        json=body,
    )
    assert replay.json() == second.json()
    after = await sandbox.get("/v1/identity/accounts/ana.silva", headers=headers())
    assert after.json()["unlock_count"] == 1


async def test_employee_cannot_restart_or_cleanup(sandbox):
    restart = await sandbox.post(
        "/v1/infra/services/payments-api/restart",
        headers=headers("employee", "ana.silva"),
        json={"reason": "please restart"},
    )
    assert restart.status_code == 403
    assert restart.json()["detail"]["error"]["code"] == "insufficient_scope"
    cleanup = await sandbox.post(
        "/v1/infra/hosts/srv-app-01/cleanup",
        headers=headers("employee", "ana.silva"),
        json={"path": "/var/log", "categories": ["app-logs"], "reason": "free space"},
    )
    assert cleanup.status_code == 403


async def test_protected_categories_rejected(sandbox):
    response = await sandbox.post(
        "/v1/infra/hosts/srv-app-01/cleanup",
        headers=headers("sre", "carla.souza"),
        json={"path": "/var/log", "categories": ["audit-archive"], "reason": "cleanup"},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["error"]["code"] == "cleanup_not_allowed"


async def test_cleanup_reduces_disk_usage(sandbox):
    response = await sandbox.post(
        "/v1/infra/hosts/srv-app-01/cleanup",
        headers=headers("sre", "carla.souza"),
        json={"path": "/var/log", "categories": ["app-logs", "tmp-cache"], "reason": "low disk"},
    )
    assert response.status_code == 200
    assert response.json()["used_pct_after"] < 80
    disk = await sandbox.get(
        "/v1/infra/hosts/srv-app-01/disk", headers=headers("sre", "carla.souza")
    )
    assert disk.json()["volumes"][0]["used_pct"] < 80


async def test_restart_recovers_dependency(sandbox):
    response = await sandbox.post(
        "/v1/infra/services/payments-api/restart",
        headers=headers("sre", "carla.souza"),
        json={"reason": "pool exhaustion"},
    )
    assert response.status_code == 200
    assert response.json()["recovered_dependency"] == "payments-db"
    status = await sandbox.get(
        "/v1/monitoring/services/payments-api", headers=headers("sre", "carla.souza")
    )
    assert status.json()["status"] == "healthy"


async def test_tenant_isolation(sandbox):
    response = await sandbox.get(
        "/v1/identity/users/ana.silva@acme.example", headers=headers(tenant="tenant-globex")
    )
    assert response.status_code == 404
    tickets = await sandbox.get("/v1/desk/tickets", headers=headers(tenant="tenant-globex"))
    refs = [ticket["ref"] for ticket in tickets.json()["tickets"]]
    assert refs == ["TKT-2001"]


async def test_document_acl_blocks_restricted_article(sandbox):
    denied = await sandbox.get(
        "/v1/kb/articles/kb-forensics-007", headers=headers("support_agent", "bruno.costa")
    )
    assert denied.status_code == 403
    allowed = await sandbox.get(
        "/v1/kb/articles/kb-forensics-007", headers=headers("sre", "carla.souza")
    )
    assert allowed.status_code == 200


async def test_missing_actor_context_is_rejected(sandbox):
    response = await sandbox.get(
        "/v1/monitoring/services", headers={"Authorization": "Bearer test-service-token"}
    )
    assert response.status_code == 400
    bad_token = await sandbox.get(
        "/v1/monitoring/services", headers={**headers(), "Authorization": "Bearer wrong"}
    )
    assert bad_token.status_code == 401
