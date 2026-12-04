"""Runs abandonados por worker morto voltam para a fila; runs vivos não.

Sem isso, um worker interrompido deixa o run em `running` para sempre: ninguém
mais o reivindica, o usuário nunca recebe resposta e a fila "parece" vazia.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from aesa_core.config import Settings
from aesa_core.db import Database
from aesa_core.models import ChatSession, Tenant, User, WorkflowRun
from aesa_worker.main import recover_stale_runs

from tests.conftest import login, start_run, wait_run


async def _db(tmp_path) -> Database:
    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'worker.db'}")
    await db.create_all()
    async with db.session() as session:
        session.add(Tenant(id="tenant-acme", slug="acme", name="Acme"))
        await session.commit()
        session.add(
            User(
                id="user-1",
                tenant_id="tenant-acme",
                email="probe@acme.example",
                full_name="Probe",
                role="sre",
                password_hash="x",
            )
        )
        await session.commit()
        session.add(
            ChatSession(id="session-1", tenant_id="tenant-acme", user_id="user-1", title="t")
        )
        await session.commit()
    return db


def _run(run_id: str, status: str, started_at: datetime) -> WorkflowRun:
    return WorkflowRun(
        id=run_id,
        tenant_id="tenant-acme",
        session_id="session-1",
        user_id="user-1",
        status=status,
        current_node="execute_tool",
        state={},
        started_at=started_at,
    )


async def test_stale_running_run_is_requeued(tmp_path):
    db = await _db(tmp_path)
    try:
        async with db.session() as session:
            session.add(_run("run-old", "running", datetime.now(UTC) - timedelta(seconds=3600)))
            await session.commit()

        settings = Settings(env="test", stale_run_seconds=900)
        assert await recover_stale_runs(settings, db) == 1

        async with db.session() as session:
            row = await session.get(WorkflowRun, "run-old")
            assert row is not None and row.status == "queued"
    finally:
        await db.dispose()


async def test_fresh_run_and_other_states_are_untouched(tmp_path):
    db = await _db(tmp_path)
    try:
        now = datetime.now(UTC)
        async with db.session() as session:
            session.add(_run("run-fresh", "running", now))
            session.add(_run("run-paused", "awaiting_approval", now - timedelta(hours=5)))
            session.add(_run("run-done", "completed", now - timedelta(hours=5)))
            await session.commit()

        settings = Settings(env="test", stale_run_seconds=900)
        assert await recover_stale_runs(settings, db) == 0

        async with db.session() as session:
            assert (await session.get(WorkflowRun, "run-fresh")).status == "running"
            assert (await session.get(WorkflowRun, "run-paused")).status == "awaiting_approval"
            assert (await session.get(WorkflowRun, "run-done")).status == "completed"
    finally:
        await db.dispose()


async def test_dlq_item_can_be_reprocessed_by_an_admin(api):
    """Reprocessamento administrativo: item sai da DLQ, run volta para a fila e a
    operação é auditada. Só o tenant dono do item pode fazer isso."""
    from aesa_core.models import WorkflowRun

    admin = await login(api, "admin@acme.example")
    employee = await login(api, "joao.pereira@acme.example")
    run_id = await start_run(api, employee, "O checkout está retornando erro 500.")
    await wait_run(api, employee, run_id, states={"completed", "escalated", "failed", "blocked"})

    orchestrator = api.app.state.orchestrator
    async with api.app.state.db.session() as session:
        run = await session.get(WorkflowRun, run_id)
        tenant_id = run.tenant_id
    await orchestrator.dlq.push(
        run_id=run_id, tenant_id=tenant_id, reason="drill", attempts=orchestrator.dlq.max_attempts
    )

    listed = await api.get("/api/v1/admin/dlq", headers=admin)
    assert listed.status_code == 200
    assert any(item["run_id"] == run_id for item in listed.json()["items"])

    response = await api.post(f"/api/v1/admin/dlq/{run_id}/reprocess", headers=admin)
    assert response.status_code == 200, response.text
    assert response.json()["removed_from_dlq"] is True

    after = await api.get("/api/v1/admin/dlq", headers=admin)
    assert all(item["run_id"] != run_id for item in after.json()["items"])

    audit = await api.get("/api/v1/audit", headers=admin)
    assert "admin.dlq.reprocess" in [entry["action"] for entry in audit.json()["items"]]


async def test_dlq_reprocessing_requires_admin(api):
    employee = await login(api, "joao.pereira@acme.example")
    response = await api.post("/api/v1/admin/dlq/qualquer-run/reprocess", headers=employee)
    assert response.status_code == 403
