from __future__ import annotations

import pytest
from aesa_core.audit import AuditLog, verify_chain
from aesa_core.db import Database
from aesa_core.models import AuditEntry, Base
from sqlalchemy import update


@pytest.fixture
async def db(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path}/audit.db", metadata=Base.metadata)
    await database.create_all()
    yield database
    await database.dispose()


async def test_chain_is_valid_and_detects_tampering(db):
    async with db.session() as session:
        log = AuditLog(session)
        for index in range(5):
            await log.append(
                tenant_id="t1",
                action=f"action.{index}",
                actor_id="u1",
                resource=f"r{index}",
                payload={"index": index},
            )
        assert (await verify_chain(session, "t1"))["valid"] is True

        await session.execute(
            update(AuditEntry).where(AuditEntry.seq == 3).values(payload={"index": 999})
        )
        await session.commit()
        result = await verify_chain(session, "t1")
        assert result["valid"] is False
        assert result["broken_at"] == 3


async def test_chain_is_per_tenant(db):
    async with db.session() as session:
        log = AuditLog(session)
        await log.append(tenant_id="t1", action="a")
        await log.append(tenant_id="t2", action="b")
        await log.append(tenant_id="t1", action="c")
    async with db.session() as session:
        assert (await verify_chain(session, "t1"))["checked"] == 2
        assert (await verify_chain(session, "t2"))["checked"] == 1
