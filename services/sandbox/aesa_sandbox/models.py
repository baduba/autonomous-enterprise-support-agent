from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from aesa_core.timeutil import UTCDateTime
from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class SBUser(Base):
    __tablename__ = "sb_users"
    __table_args__ = (UniqueConstraint("tenant_id", "email", name="uq_sb_user"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    email: Mapped[str] = mapped_column(String(254))
    display_name: Mapped[str] = mapped_column(String(120))
    department: Mapped[str] = mapped_column(String(80))
    manager_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    is_contractor: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(20), default="active")


class SBAccount(Base):
    __tablename__ = "sb_accounts"
    __table_args__ = (UniqueConstraint("tenant_id", "username", name="uq_sb_account"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    username: Mapped[str] = mapped_column(String(80))
    email: Mapped[str] = mapped_column(String(254))
    status: Mapped[str] = mapped_column(String(20), default="active")
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    locked_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    unlock_count: Mapped[int] = mapped_column(Integer, default=0)


class SBService(Base):
    __tablename__ = "sb_services"
    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_sb_service"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    name: Mapped[str] = mapped_column(String(80))
    display_name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), default="healthy")
    version: Mapped[str] = mapped_column(String(20), default="1.0.0")
    owner_team: Mapped[str] = mapped_column(String(80), default="platform")
    environment: Mapped[str] = mapped_column(String(20), default="production")
    dependencies: Mapped[list[str]] = mapped_column(JSON, default=list)
    restart_count: Mapped[int] = mapped_column(Integer, default=0)
    last_restart_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class SBLog(Base):
    __tablename__ = "sb_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    service: Mapped[str] = mapped_column(String(80), index=True)
    level: Mapped[str] = mapped_column(String(10))
    message: Mapped[str] = mapped_column(Text)
    request_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class SBMetric(Base):
    __tablename__ = "sb_metrics"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    service: Mapped[str] = mapped_column(String(80), index=True)
    metric: Mapped[str] = mapped_column(String(60))
    value: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(20), default="")
    ts: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class SBDisk(Base):
    __tablename__ = "sb_disks"
    __table_args__ = (UniqueConstraint("tenant_id", "host", "path", name="uq_sb_disk"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    host: Mapped[str] = mapped_column(String(80))
    path: Mapped[str] = mapped_column(String(200))
    total_gb: Mapped[float] = mapped_column(Float)
    used_gb: Mapped[float] = mapped_column(Float)
    cleanup_candidates: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    last_cleanup_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class SBAsset(Base):
    __tablename__ = "sb_assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    hostname: Mapped[str] = mapped_column(String(80), index=True)
    kind: Mapped[str] = mapped_column(String(40), default="server")
    owner_email: Mapped[str] = mapped_column(String(254))
    criticality: Mapped[str] = mapped_column(String(20), default="medium")
    environment: Mapped[str] = mapped_column(String(20), default="production")
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)


class SBArticle(Base):
    __tablename__ = "sb_articles"
    __table_args__ = (UniqueConstraint("tenant_id", "doc_key", name="uq_sb_article"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    doc_key: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    acl_roles: Mapped[list[str]] = mapped_column(JSON, default=list)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class SBTicket(Base):
    __tablename__ = "sb_tickets"
    __table_args__ = (UniqueConstraint("tenant_id", "ref", name="uq_sb_ticket"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    ref: Mapped[str] = mapped_column(String(30))
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    requester_email: Mapped[str] = mapped_column(String(254))
    severity: Mapped[str] = mapped_column(String(10), default="P3")
    status: Mapped[str] = mapped_column(String(20), default="open")
    assignee: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class SBIdempotency(Base):
    __tablename__ = "sb_idempotency"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    endpoint: Mapped[str] = mapped_column(String(200))
    response: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class SBAudit(Base):
    __tablename__ = "sb_audit"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(40), index=True)
    actor: Mapped[str] = mapped_column(String(120))
    actor_role: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(80))
    resource: Mapped[str] = mapped_column(String(200))
    outcome: Mapped[str] = mapped_column(String(20), default="ok")
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    ts: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
