from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditEntry

GENESIS = "0" * 64


def iso_utc(value: datetime) -> str:
    """Normalise timestamps so SQLite (naive) and Postgres (aware) hash alike."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def compute_hash(
    *,
    tenant_id: str,
    seq: int,
    action: str,
    resource: str,
    decision: str,
    actor_id: str | None,
    payload: dict[str, Any],
    prev_hash: str,
    created_at: str,
) -> str:
    body = canonical(
        {
            "tenant_id": tenant_id,
            "seq": seq,
            "actor_id": actor_id,
            "action": action,
            "resource": resource,
            "decision": decision,
            "payload": payload,
            "prev_hash": prev_hash,
            "created_at": created_at,
        }
    )
    return hashlib.sha256(body.encode()).hexdigest()


class AuditLog:
    """Append-only, tamper-evident audit trail.

    Each entry commits to the previous entry hash, so deleting or mutating an
    entry breaks verification of every later entry in the tenant chain.
    """

    def __init__(self, session: AsyncSession):
        self.session = session

    async def append(
        self,
        *,
        tenant_id: str,
        action: str,
        actor_id: str | None = None,
        actor_role: str = "system",
        resource: str = "",
        decision: str = "allow",
        payload: dict[str, Any] | None = None,
    ) -> AuditEntry:
        payload = payload or {}
        for attempt in range(4):
            last = (
                await self.session.execute(
                    select(AuditEntry)
                    .where(AuditEntry.tenant_id == tenant_id)
                    .order_by(AuditEntry.seq.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
            seq = 1 if last is None else last.seq + 1
            prev_hash = GENESIS if last is None else last.entry_hash
            created_at = datetime.now(UTC)
            entry = AuditEntry(
                tenant_id=tenant_id,
                seq=seq,
                actor_id=actor_id,
                actor_role=actor_role,
                action=action,
                resource=resource,
                decision=decision,
                payload=payload,
                prev_hash=prev_hash,
                entry_hash=compute_hash(
                    tenant_id=tenant_id,
                    seq=seq,
                    action=action,
                    resource=resource,
                    decision=decision,
                    actor_id=actor_id,
                    payload=payload,
                    prev_hash=prev_hash,
                    created_at=iso_utc(created_at),
                ),
                created_at=created_at,
            )
            self.session.add(entry)
            try:
                await self.session.commit()
                return entry
            except IntegrityError:
                await self.session.rollback()
                if attempt == 3:
                    raise
        raise RuntimeError("unreachable")


async def verify_chain(session: AsyncSession, tenant_id: str) -> dict[str, Any]:
    rows = (
        (
            await session.execute(
                select(AuditEntry)
                .where(AuditEntry.tenant_id == tenant_id)
                .order_by(AuditEntry.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    prev_hash = GENESIS
    expected_seq = 1
    for row in rows:
        if row.seq != expected_seq:
            return {
                "valid": False,
                "checked": expected_seq - 1,
                "reason": f"sequence gap: expected {expected_seq}, found {row.seq}",
                "broken_at": row.seq,
            }
        recomputed = compute_hash(
            tenant_id=row.tenant_id,
            seq=row.seq,
            action=row.action,
            resource=row.resource,
            decision=row.decision,
            actor_id=row.actor_id,
            payload=row.payload,
            prev_hash=row.prev_hash,
            created_at=iso_utc(row.created_at),
        )
        if row.prev_hash != prev_hash:
            return {
                "valid": False,
                "checked": expected_seq - 1,
                "reason": f"prev_hash mismatch at seq {row.seq}",
                "broken_at": row.seq,
            }
        if recomputed != row.entry_hash:
            return {
                "valid": False,
                "checked": expected_seq - 1,
                "reason": f"entry_hash mismatch at seq {row.seq}",
                "broken_at": row.seq,
            }
        prev_hash = row.entry_hash
        expected_seq += 1
    return {"valid": True, "checked": len(rows), "reason": None, "broken_at": None}
