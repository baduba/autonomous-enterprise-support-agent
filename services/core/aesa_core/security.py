from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from pydantic import BaseModel

from .config import Settings

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    derived = hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p)
    )
    return hmac.compare_digest(derived.hex(), digest_hex)


class Principal(BaseModel):
    user_id: str
    tenant_id: str
    email: str
    full_name: str
    role: str
    locale: str = "pt-BR"


ROLE_PERMISSIONS: dict[str, set[str]] = {
    "employee": {"session:write", "session:read_own", "incident:create", "kb:read"},
    "support_agent": {
        "session:write",
        "session:read_own",
        "session:read_tenant",
        "incident:create",
        "incident:write",
        "incident:read",
        "kb:read",
        "account:unlock",
        "metrics:read",
    },
    "sre": {
        "session:write",
        "session:read_own",
        "session:read_tenant",
        "incident:create",
        "incident:write",
        "incident:read",
        "kb:read",
        "account:unlock",
        "infra:operate",
        "metrics:read",
    },
    "approver": {
        "session:write",
        "session:read_own",
        "session:read_tenant",
        "incident:read",
        "approval:read",
        "approval:decide",
        "kb:read",
        "audit:read",
        "metrics:read",
    },
    "auditor": {
        "session:read_tenant",
        "incident:read",
        "approval:read",
        "audit:read",
        "metrics:read",
        "kb:read",
    },
    "admin": {
        "session:write",
        "session:read_own",
        "session:read_tenant",
        "incident:create",
        "incident:write",
        "incident:read",
        "approval:read",
        "approval:decide",
        "audit:read",
        "metrics:read",
        "kb:read",
        "admin:reset",
        "admin:governance",
        "admin:failures",
        "account:unlock",
        "infra:operate",
    },
}


def permissions_for(role: str) -> set[str]:
    return set(ROLE_PERMISSIONS.get(role, set()))


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, set())


def create_access_token(principal: Principal, settings: Settings) -> tuple[str, int]:
    now = datetime.now(UTC)
    expires = now + timedelta(seconds=settings.jwt_ttl_seconds)
    payload: dict[str, Any] = {
        "sub": principal.user_id,
        "tid": principal.tenant_id,
        "email": principal.email,
        "name": principal.full_name,
        "role": principal.role,
        "locale": principal.locale,
        "iss": settings.jwt_issuer,
        "iat": int(now.timestamp()),
        "exp": int(expires.timestamp()),
        "jti": secrets.token_urlsafe(16),
    }
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return token, settings.jwt_ttl_seconds


def decode_access_token(token: str, settings: Settings) -> Principal:
    payload = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_algorithm],
        issuer=settings.jwt_issuer,
        options={"require": ["exp", "sub", "tid"]},
    )
    return Principal(
        user_id=payload["sub"],
        tenant_id=payload["tid"],
        email=payload.get("email", ""),
        full_name=payload.get("name", ""),
        role=payload.get("role", "employee"),
        locale=payload.get("locale", "pt-BR"),
    )


def redact(value: str, *, keep: int = 4) -> str:
    """Redact a secret while keeping a short fingerprint for correlation."""
    if not value:
        return ""
    if len(value) <= keep:
        return "*" * len(value)
    return f"{'*' * (len(value) - keep)}{value[-keep:]}"
