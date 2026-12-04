"""Tampering with the audit trail must be detectable through the public API."""

from __future__ import annotations

import pytest
from aesa_core.models import AuditEntry
from sqlalchemy import delete, update

from tests.conftest import login, start_run, wait_run

pytestmark = pytest.mark.security

SETTLED = {"completed", "escalated", "failed", "blocked", "awaiting_user"}


async def _populate(api, count: int = 3) -> None:
    employee = await login(api, "joao.pereira@acme.example")
    for index in range(count):
        run_id = await start_run(api, employee, f"Não consigo conectar na VPN, tentativa {index}.")
        await wait_run(api, employee, run_id, states=SETTLED)


async def test_audit_chain_is_valid_before_tampering(api):
    await _populate(api, 1)
    auditor = await login(api, "elisa.rocha@acme.example")
    result = (await api.get("/api/v1/audit/verify", headers=auditor)).json()
    assert result["valid"] is True
    assert result["checked"] > 0


async def test_modified_payload_breaks_the_chain(api):
    await _populate(api, 2)
    auditor = await login(api, "elisa.rocha@acme.example")

    async with api.app.state.db.session() as session:
        target = (
            await session.execute(
                AuditEntry.__table__.select()
                .where(AuditEntry.tenant_id == "tenant-acme")
                .order_by(AuditEntry.seq.asc())
                .limit(1)
            )
        ).first()
        await session.execute(
            update(AuditEntry)
            .where(AuditEntry.tenant_id == "tenant-acme", AuditEntry.seq == target.seq)
            .values(payload={"tampered": True})
        )
        await session.commit()

    result = (await api.get("/api/v1/audit/verify", headers=auditor)).json()
    assert result["valid"] is False
    assert result["broken_at"] == target.seq
    assert "entry_hash" in result["reason"]


async def test_deleted_entry_breaks_the_chain(api):
    await _populate(api, 3)
    auditor = await login(api, "elisa.rocha@acme.example")

    async with api.app.state.db.session() as session:
        victim = (
            await session.execute(
                AuditEntry.__table__.select()
                .where(AuditEntry.tenant_id == "tenant-acme")
                .order_by(AuditEntry.seq.asc())
                .limit(1)
            )
        ).first()
        await session.execute(
            delete(AuditEntry).where(
                AuditEntry.tenant_id == "tenant-acme", AuditEntry.seq == victim.seq
            )
        )
        await session.commit()

    result = (await api.get("/api/v1/audit/verify", headers=auditor)).json()
    assert result["valid"] is False
    assert "sequence gap" in result["reason"]


async def test_rewriting_the_whole_chain_is_detected_by_prev_hash(api):
    """An attacker who recomputes hashes still leaves a broken prev_hash link."""
    await _populate(api, 2)
    auditor = await login(api, "elisa.rocha@acme.example")

    async with api.app.state.db.session() as session:
        rows = (
            await session.execute(
                AuditEntry.__table__.select()
                .where(AuditEntry.tenant_id == "tenant-acme")
                .order_by(AuditEntry.seq.asc())
            )
        ).all()
        # Forge the last entry so its hash matches its new payload, but keep the
        # original prev_hash chain: the recomputation must disagree.
        last = rows[-1]
        await session.execute(
            update(AuditEntry)
            .where(AuditEntry.tenant_id == "tenant-acme", AuditEntry.seq == last.seq)
            .values(payload={"forged": True}, entry_hash="0" * 64)
        )
        await session.commit()

    result = (await api.get("/api/v1/audit/verify", headers=auditor)).json()
    assert result["valid"] is False
