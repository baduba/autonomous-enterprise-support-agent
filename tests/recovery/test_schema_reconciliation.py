"""Regression: an upgraded image must repair its own schema.

`create_all` never alters existing tables, so a database created by an older
release kept `run_steps` without `started_at` and every step insert raised
`column "started_at" of relation "run_steps" does not exist`. That is the failure
these tests pin down.
"""

from __future__ import annotations

from aesa_core.db import Database
from aesa_core.schema import assert_no_destructive_drift
from sqlalchemy import text

LEGACY_TABLES = {
    "run_steps": (
        "CREATE TABLE run_steps ("
        "id VARCHAR(36) NOT NULL PRIMARY KEY, run_id VARCHAR(36) NOT NULL, "
        "tenant_id VARCHAR(36) NOT NULL, seq INTEGER NOT NULL, node VARCHAR(60) NOT NULL, "
        "agent VARCHAR(40) NOT NULL, status VARCHAR(20) NOT NULL, summary TEXT NOT NULL, "
        "detail JSON NOT NULL, latency_ms INTEGER NOT NULL, "
        "created_at TIMESTAMP NOT NULL)"
    ),
    "llm_usage": (
        "CREATE TABLE llm_usage ("
        "id VARCHAR(36) NOT NULL PRIMARY KEY, tenant_id VARCHAR(36) NOT NULL, "
        "user_id VARCHAR(36) NOT NULL, session_id VARCHAR(36), run_id VARCHAR(36), "
        "provider VARCHAR(40) NOT NULL, model VARCHAR(80) NOT NULL, "
        "prompt_tokens INTEGER NOT NULL, completion_tokens INTEGER NOT NULL, "
        "cost_usd FLOAT NOT NULL, cached BOOLEAN NOT NULL)"
    ),
}


async def _legacy_database(url: str) -> Database:
    db = Database(url)
    async with db.engine.begin() as conn:
        for ddl in LEGACY_TABLES.values():
            await conn.execute(text(ddl))
        await conn.execute(
            text(
                "INSERT INTO run_steps (id, run_id, tenant_id, seq, node, agent, status, "
                "summary, detail, latency_ms, created_at) VALUES "
                "('step-1', 'run-1', 'tenant-acme', 1, 'authenticate', 'supervisor', "
                "'completed', '', '{}', 12, CURRENT_TIMESTAMP)"
            )
        )
    return db


async def test_create_all_adds_columns_missing_from_an_older_release(tmp_path):
    db = await _legacy_database(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    try:
        await db.create_all()
        async with db.engine.connect() as conn:
            steps = {
                row[1] for row in (await conn.exec_driver_sql("PRAGMA table_info(run_steps)")).all()
            }
            usage = {
                row[1] for row in (await conn.exec_driver_sql("PRAGMA table_info(llm_usage)")).all()
            }
            assert "started_at" in steps
            assert "stage" in usage
            # Existing rows must survive and be backfilled, not deleted.
            rows = (
                await conn.execute(text("SELECT id, started_at FROM run_steps WHERE id = 'step-1'"))
            ).all()
            assert rows and rows[0][1] is not None
    finally:
        await db.dispose()


async def test_reconciled_schema_accepts_the_new_columns(tmp_path):
    db = await _legacy_database(f"sqlite+aiosqlite:///{tmp_path / 'writes.db'}")
    try:
        await db.create_all()
        async with db.engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO llm_usage (id, tenant_id, user_id, provider, model, "
                    "prompt_tokens, completion_tokens, cost_usd, cached, stage) "
                    "VALUES ('u1', 'tenant-acme', 'user-1', 'simulated', 'sim-1', "
                    "10, 5, 0.0, 0, 'decide')"
                )
            )
            stored = (
                await conn.execute(text("SELECT stage FROM llm_usage WHERE id = 'u1'"))
            ).scalar_one()
            assert stored == "decide"
    finally:
        await db.dispose()


async def test_reconcile_is_idempotent(tmp_path):
    db = await _legacy_database(f"sqlite+aiosqlite:///{tmp_path / 'twice.db'}")
    try:
        await db.create_all()
        await db.create_all()  # a second boot must be a no-op
        async with db.engine.begin() as conn:
            orphans = await conn.run_sync(assert_no_destructive_drift, db.metadata)
        assert orphans == []
    finally:
        await db.dispose()
