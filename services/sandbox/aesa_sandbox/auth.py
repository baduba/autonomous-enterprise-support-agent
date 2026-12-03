from __future__ import annotations

import hmac
from dataclasses import dataclass, field

from aesa_core.config import Settings
from fastapi import Header, HTTPException, Request, status

ROLE_SCOPES: dict[str, set[str]] = {
    "employee": {"read"},
    "support_agent": {"read", "ticket:write", "account:unlock"},
    "sre": {"read", "ticket:write", "infra:operate"},
    "approver": {"read", "ticket:write"},
    "auditor": {"read"},
    "admin": {"read", "ticket:write", "account:unlock", "infra:operate"},
}


@dataclass
class SandboxContext:
    tenant_id: str
    actor: str
    role: str
    scopes: set[str] = field(default_factory=set)

    def require(self, scope: str) -> None:
        if scope not in self.scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": {
                        "code": "insufficient_scope",
                        "message": f"role '{self.role}' lacks scope '{scope}'",
                    }
                },
            )


def get_settings_from_app(request: Request) -> Settings:
    return request.app.state.settings


async def sandbox_context(
    request: Request,
    authorization: str | None = Header(default=None),
    x_tenant: str | None = Header(default=None),
    x_actor: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
) -> SandboxContext:
    settings: Settings = get_settings_from_app(request)
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": {"code": "unauthenticated", "message": "missing service token"}},
        )
    token = authorization.split(" ", 1)[1]
    if not hmac.compare_digest(token, settings.sandbox_service_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": {"code": "invalid_token", "message": "invalid service token"}},
        )
    if not x_tenant or not x_actor or not x_actor_role:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": {
                    "code": "missing_actor_context",
                    "message": "X-Tenant, X-Actor and X-Actor-Role headers are required",
                }
            },
        )
    if x_actor_role not in ROLE_SCOPES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": {"code": "unknown_role", "message": f"unknown role '{x_actor_role}'"}},
        )
    return SandboxContext(
        tenant_id=x_tenant,
        actor=x_actor,
        role=x_actor_role,
        scopes=set(ROLE_SCOPES[x_actor_role]),
    )
