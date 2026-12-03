from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from aesa_agent.rag.ingest import ingest_from_sandbox
from aesa_agent.tools.client import SandboxClient
from aesa_core.config import Settings
from aesa_core.models import Incident, KBChunk, Tenant, User
from aesa_core.security import hash_password
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("aesa.api.seed")

TENANTS = [
    {"slug": "acme", "id": "tenant-acme", "name": "Acme Corporation (synthetic)"},
    {"slug": "globex", "id": "tenant-globex", "name": "Globex Industries (synthetic)"},
]

DEMO_USERS: list[dict[str, Any]] = [
    {
        "tenant": "tenant-acme",
        "email": "ana.silva@acme.example",
        "full_name": "Ana Silva",
        "role": "employee",
        "department": "Finance",
        "locale": "pt-BR",
    },
    {
        "tenant": "tenant-acme",
        "email": "joao.pereira@acme.example",
        "full_name": "João Pereira",
        "role": "employee",
        "department": "Sales",
        "locale": "pt-BR",
    },
    {
        "tenant": "tenant-acme",
        "email": "bruno.costa@acme.example",
        "full_name": "Bruno Costa",
        "role": "support_agent",
        "department": "IT Support",
        "locale": "pt-BR",
    },
    {
        "tenant": "tenant-acme",
        "email": "carla.souza@acme.example",
        "full_name": "Carla Souza",
        "role": "sre",
        "department": "SRE",
        "locale": "pt-BR",
    },
    {
        "tenant": "tenant-acme",
        "email": "diego.lima@acme.example",
        "full_name": "Diego Lima",
        "role": "approver",
        "department": "IT Management",
        "locale": "pt-BR",
    },
    {
        "tenant": "tenant-acme",
        "email": "elisa.rocha@acme.example",
        "full_name": "Elisa Rocha",
        "role": "auditor",
        "department": "Compliance",
        "locale": "en-US",
    },
    {
        "tenant": "tenant-acme",
        "email": "admin@acme.example",
        "full_name": "AESA Admin",
        "role": "admin",
        "department": "Platform",
        "locale": "en-US",
    },
    {
        "tenant": "tenant-globex",
        "email": "zoe.silva@globex.example",
        "full_name": "Zoe Silva",
        "role": "employee",
        "department": "Operations",
        "locale": "en-US",
    },
    {
        "tenant": "tenant-globex",
        "email": "victor.hugo@globex.example",
        "full_name": "Victor Hugo",
        "role": "admin",
        "department": "Platform",
        "locale": "en-US",
    },
]

SLA_HOURS = {"P1": 4, "P2": 8, "P3": 24, "P4": 72}


async def seed_identity(session: AsyncSession, settings: Settings) -> bool:
    existing = (await session.execute(select(func.count(Tenant.id)))).scalar_one()
    if existing:
        return False
    session.add_all([Tenant(id=t["id"], name=t["name"], slug=t["slug"]) for t in TENANTS])
    password_hash = hash_password(settings.demo_password)
    session.add_all(
        [
            User(
                tenant_id=user["tenant"],
                email=user["email"],
                full_name=user["full_name"],
                role=user["role"],
                department=user["department"],
                locale=user["locale"],
                password_hash=password_hash,
            )
            for user in DEMO_USERS
        ]
    )
    await session.commit()
    return True


async def seed_knowledge(session: AsyncSession, settings: Settings, search_index: Any) -> dict:
    reports: dict[str, Any] = {}
    for tenant in TENANTS:
        count = (
            await session.execute(
                select(func.count(KBChunk.id)).where(KBChunk.tenant_id == tenant["id"])
            )
        ).scalar_one()
        if count:
            reports[tenant["slug"]] = {"skipped": True, "chunks": count}
            continue
        client = SandboxClient(
            settings.sandbox_base_url,
            settings.sandbox_service_token,
            tenant_id=tenant["id"],
            actor="aesa-seed",
            role="admin",
            timeout=settings.sandbox_timeout_seconds,
        )
        try:
            report = await ingest_from_sandbox(
                session=session,
                sandbox_client=client,
                tenant_id=tenant["id"],
                search_index=search_index,
                dim=settings.embedding_dim,
            )
            reports[tenant["slug"]] = report.to_dict()
        except Exception as exc:  # noqa: BLE001 - seed must not crash the API
            logger.warning("knowledge ingestion failed for %s: %s", tenant["slug"], exc)
            reports[tenant["slug"]] = {"error": str(exc)}
        finally:
            await client.aclose()
    return reports


async def mirror_tickets(session: AsyncSession, settings: Settings) -> int:
    created = 0
    for tenant in TENANTS:
        client = SandboxClient(
            settings.sandbox_base_url,
            settings.sandbox_service_token,
            tenant_id=tenant["id"],
            actor="aesa-seed",
            role="admin",
            timeout=settings.sandbox_timeout_seconds,
        )
        try:
            payload = await client.get("/v1/desk/tickets")
        except Exception:  # noqa: BLE001
            await client.aclose()
            continue
        for ticket in payload.get("tickets", []):
            exists = (
                await session.execute(
                    select(Incident).where(
                        Incident.tenant_id == tenant["id"], Incident.ref == ticket["ref"]
                    )
                )
            ).scalar_one_or_none()
            if exists:
                continue
            hours = SLA_HOURS.get(ticket["severity"], 24)
            session.add(
                Incident(
                    tenant_id=tenant["id"],
                    ref=ticket["ref"],
                    subject=ticket["subject"],
                    description=ticket["description"],
                    severity=ticket["severity"],
                    status=ticket["status"],
                    assignee=ticket.get("assignee"),
                    external_id=ticket["ref"],
                    sla_due_at=datetime.now(UTC) + timedelta(hours=hours),
                    evidence=[{"kind": "seed", "source": "sandbox-service-desk"}],
                )
            )
            created += 1
        await client.aclose()
    await session.commit()
    return created


async def seed_all(session: AsyncSession, settings: Settings, search_index: Any) -> dict:
    identity_created = await seed_identity(session, settings)
    knowledge = await seed_knowledge(session, settings, search_index)
    tickets = await mirror_tickets(session, settings)
    return {
        "identity_created": identity_created,
        "knowledge": knowledge,
        "tickets_mirrored": tickets,
    }
