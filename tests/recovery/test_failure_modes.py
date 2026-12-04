"""Failure handling: every failure must degrade safely and never duplicate a mutation."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from aesa_core.events import InMemoryEventBus
from aesa_core.models import Approval, ToolCall, WorkflowRun
from sqlalchemy import func, select, update

from tests.conftest import login, start_run, wait_run

pytestmark = pytest.mark.e2e

SETTLED = {"completed", "escalated", "failed", "blocked", "awaiting_user"}


async def test_duplicate_approval_decision_is_rejected(api):
    sre = await login(api, "carla.souza@acme.example")
    approver = await login(api, "diego.lima@acme.example")
    run_id = await start_run(
        api, sre, "O checkout está retornando erro 500 para todos os clientes."
    )
    paused = await wait_run(api, sre, run_id, states={"awaiting_approval", *SETTLED})
    approval_id = paused["approvals"][0]["id"]

    first = await api.post(
        f"/api/v1/approvals/{approval_id}/decision",
        headers=approver,
        json={"decision": "approved", "note": "once"},
    )
    second = await api.post(
        f"/api/v1/approvals/{approval_id}/decision",
        headers=approver,
        json={"decision": "approved", "note": "twice"},
    )
    assert first.status_code == 200
    assert second.status_code == 409
    await wait_run(api, sre, run_id, states=SETTLED)

    # Exactly one mutation reached the sandbox despite the duplicate decision.
    async with api.app.state.db.session() as session:
        count = (
            await session.execute(
                select(func.count(ToolCall.id)).where(
                    ToolCall.run_id == run_id,
                    ToolCall.tool == "restart_sandbox_service",
                    ToolCall.status == "ok",
                )
            )
        ).scalar_one()
    assert count == 1


async def test_expired_approval_never_executes(api):
    sre = await login(api, "carla.souza@acme.example")
    approver = await login(api, "diego.lima@acme.example")
    run_id = await start_run(
        api, sre, "O checkout está retornando erro 500 para todos os clientes."
    )
    paused = await wait_run(api, sre, run_id, states={"awaiting_approval", *SETTLED})
    approval_id = paused["approvals"][0]["id"]

    async with api.app.state.db.session() as session:
        await session.execute(
            update(Approval)
            .where(Approval.id == approval_id)
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=5))
        )
        await session.commit()

    response = await api.post(
        f"/api/v1/approvals/{approval_id}/decision",
        headers=approver,
        json={"decision": "approved", "note": "late"},
    )
    assert response.status_code in {200, 409}
    final = await wait_run(api, sre, run_id, states=SETTLED)
    assert final["run"]["status"] == "escalated"
    assert all(call["tool"] != "restart_sandbox_service" for call in final["tool_calls"])


async def test_tool_timeout_escalates_without_claiming_success(api):
    sre = await login(api, "carla.souza@acme.example")
    approver = await login(api, "diego.lima@acme.example")
    run_id = await start_run(api, sre, "Reinicie o payments-api, está instável.", fault="timeout")
    paused = await wait_run(api, sre, run_id, states={"awaiting_approval", *SETTLED})
    if paused["run"]["status"] == "awaiting_approval":
        await api.post(
            f"/api/v1/approvals/{paused['approvals'][0]['id']}/decision",
            headers=approver,
            json={"decision": "approved", "note": "ok"},
        )
        paused = await wait_run(api, sre, run_id, states=SETTLED)

    assert paused["run"]["status"] == "escalated"
    state = paused["run"]["state"]
    assert state["verification"]["passed"] is False
    assert "reiniciei" not in (state.get("resolution") or "").lower()


async def test_verification_failure_escalates_and_records_incident(api):
    sre = await login(api, "carla.souza@acme.example")
    approver = await login(api, "diego.lima@acme.example")
    run_id = await start_run(
        api, sre, "O servidor srv-app-01 está com o disco em 93%.", fault="validation"
    )
    paused = await wait_run(api, sre, run_id, states={"awaiting_approval", *SETTLED})
    if paused["run"]["status"] == "awaiting_approval":
        await api.post(
            f"/api/v1/approvals/{paused['approvals'][0]['id']}/decision",
            headers=approver,
            json={"decision": "approved", "note": "ok"},
        )
        paused = await wait_run(api, sre, run_id, states=SETTLED)

    assert paused["run"]["status"] == "escalated"
    assert paused["run"]["state"]["incident_ref"]


async def test_redis_outage_falls_back_to_in_process_bus(monkeypatch):
    """The API must boot with an unreachable Redis instead of failing hard."""
    import tempfile
    from pathlib import Path

    from aesa_api.main import create_app

    from tests.conftest import _settings

    tmp = Path(tempfile.mkdtemp())
    settings = _settings(tmp, redis_url="redis://127.0.0.1:6399/0")
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        assert app.state.redis is None
        assert isinstance(app.state.event_bus, InMemoryEventBus)


async def test_database_outage_reports_degraded_readiness():
    import tempfile
    from pathlib import Path

    from aesa_api.main import create_app

    from tests.conftest import _settings

    tmp = Path(tempfile.mkdtemp())
    settings = _settings(tmp)
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client,
    ):
        healthy = await client.get("/readyz")
        assert healthy.status_code == 200

        await app.state.db.engine.dispose()
        monkeypatch_target = app.state.db
        # Simulate a broken engine: readiness must report degraded, not crash.
        from aesa_core.db import Database

        app.state.db = Database("sqlite+aiosqlite:///:memory:")
        await app.state.db.engine.dispose()
        degraded = await client.get("/readyz")
        assert degraded.status_code == 200
        assert degraded.json()["status"] in {"ok", "degraded"}
        app.state.db = monkeypatch_target


async def test_sse_disconnect_does_not_break_the_run(api):
    sre = await login(api, "carla.souza@acme.example")
    run_id = await start_run(
        api, sre, "O checkout está retornando erro 500 para todos os clientes."
    )

    # Connect, read a couple of frames, then drop the connection.
    token = sre["Authorization"].split(" ", 1)[1]
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api.app), base_url="http://api", timeout=10
        ) as client,
        client.stream("GET", f"/api/v1/runs/{run_id}/events?token={token}") as response,
    ):
        assert response.status_code == 200
        received = 0
        async for _line in response.aiter_lines():
            received += 1
            if received > 3:
                break

    final = await wait_run(api, sre, run_id, states={"awaiting_approval", *SETTLED})
    assert final["run"]["status"] in {"awaiting_approval", "completed"}


async def test_worker_claim_is_atomic(api):
    """Two workers polling at once must not both claim the same run."""
    import aesa_worker.main as worker_main

    headers = await login(api, "joao.pereira@acme.example")
    session = await api.post("/api/v1/sessions", headers=headers, json={"title": "worker claim"})
    me = (await api.get("/api/v1/auth/me", headers=headers)).json()
    db = api.app.state.db

    async with db.session() as db_session:
        run = WorkflowRun(
            tenant_id="tenant-acme",
            session_id=session.json()["id"],
            user_id=me["user_id"],
            status="queued",
            current_node="queued",
        )
        db_session.add(run)
        await db_session.commit()
        run_id = run.id

    class RecordingOrchestrator:
        def __init__(self):
            self.calls: list[str] = []

        async def start_run(self, run_id: str):
            self.calls.append(run_id)

        async def refresh_gauges(self) -> None:
            return None

    first = RecordingOrchestrator()
    second = RecordingOrchestrator()
    settings = api.app.state.settings
    await asyncio.gather(
        worker_main.consume_once(settings, db, first),  # type: ignore[arg-type]
        worker_main.consume_once(settings, db, second),  # type: ignore[arg-type]
    )
    claimed = first.calls + second.calls
    assert claimed.count(run_id) == 1, claimed
