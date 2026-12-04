from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from .models import AuditEntry

GENESIS = "0" * 64

# One chain per tenant means appends must be serialised, otherwise two workers
# compute the same `seq`, one loses the unique constraint and -- worse -- the
# retry used to roll back the caller's whole session, expiring every ORM object
# the workflow was still holding (surfacing later as MissingGreenlet).
_TENANT_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}


def _tenant_lock(tenant_id: str) -> asyncio.Lock:
    """Per-tenant lock, scoped to the running event loop to survive test loops."""
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:  # pragma: no cover - defensive, always called in a task
        loop_id = 0
    return _TENANT_LOCKS.setdefault((loop_id, tenant_id), asyncio.Lock())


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

    async def _lock_chain(self, tenant_id: str) -> None:
        """Postgres: hold a transaction-scoped advisory lock for the tenant chain.

        Released by the commit at the end of `append`, so the lock only covers the
        read-compute-insert window. SQLite and other dialects fall back to the
        in-process lock, which is enough for tests and single-process dev.
        """
        bind = self.session.get_bind()
        dialect = getattr(getattr(bind, "dialect", None), "name", "")
        if dialect == "postgresql":
            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:tenant))"),
                {"tenant": tenant_id},
            )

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
        async with _tenant_lock(tenant_id):
            await self._lock_chain(tenant_id)
            return await self._append_locked(
                tenant_id=tenant_id,
                action=action,
                actor_id=actor_id,
                actor_role=actor_role,
                resource=resource,
                decision=decision,
                payload=payload,
            )

    async def _append_locked(
        self,
        *,
        tenant_id: str,
        action: str,
        actor_id: str | None,
        actor_role: str,
        resource: str,
        decision: str,
        payload: dict[str, Any],
    ) -> AuditEntry:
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
            try:
                # Savepoint, so a lost race cannot expire objects the caller holds.
                async with self.session.begin_nested():
                    self.session.add(entry)
                await self.session.commit()
                return entry
            except IntegrityError:
                if attempt == 3:
                    raise
                await asyncio.sleep(0)  # let the winning appender commit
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
