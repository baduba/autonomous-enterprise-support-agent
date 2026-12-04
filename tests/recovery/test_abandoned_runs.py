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
