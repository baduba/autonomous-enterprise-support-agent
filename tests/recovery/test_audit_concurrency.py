"""Regression: concurrent audit appends must not poison the caller's session.

Two workflows of the same tenant used to compute the same `seq`, lose the unique
constraint and then call `session.rollback()`, which expired every ORM object the
workflow still referenced. The next attribute read raised
`MissingGreenlet: greenlet_spawn has not been called` and the run was lost.
"""

from __future__ import annotations

import asyncio

from aesa_core.audit import AuditLog, verify_chain
from aesa_core.db import Database
from aesa_core.models import Tenant, User


async def _database(tmp_path) -> Database:
    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'audit.db'}")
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
                role="support_agent",
                password_hash="x",
            )
        )
        await session.commit()
    return db


async def test_concurrent_appends_keep_the_chain_gapless(tmp_path):
    db = await _database(tmp_path)
    try:
        async with db.session() as first, db.session() as second:
            holder_a = await first.get(User, "user-1")
            holder_b = await second.get(User, "user-1")
            await asyncio.gather(
                AuditLog(first).append(
                    tenant_id="tenant-acme", action="run.started", actor_id="user-1", resource="a"
                ),
                AuditLog(second).append(
                    tenant_id="tenant-acme", action="run.started", actor_id="user-1", resource="b"
                ),
            )
            # The whole point: the caller still owns live, readable objects.
            assert holder_a.id == holder_b.id == "user-1"

        async with db.session() as session:
            chain = await verify_chain(session, "tenant-acme")
            assert chain["valid"] is True, chain
            assert chain["checked"] == 2
    finally:
        await db.dispose()


async def test_audit_seq_is_sequential_under_load(tmp_path):
    db = await _database(tmp_path)
    try:

        async def write(index: int) -> None:
            async with db.session() as session:
                await AuditLog(session).append(
                    tenant_id="tenant-acme",
                    action="run.step",
                    actor_id="user-1",
                    resource=f"run-{index}",
                )

        await asyncio.gather(*(write(index) for index in range(10)))
        async with db.session() as session:
            ordered = await verify_chain(session, "tenant-acme")
            assert ordered["valid"] is True, ordered
            assert ordered["checked"] == 10
    finally:
        await db.dispose()
