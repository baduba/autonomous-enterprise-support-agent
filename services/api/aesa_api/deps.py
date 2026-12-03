from __future__ import annotations

from collections.abc import AsyncIterator

from aesa_core.config import Settings
from aesa_core.db import Database
from aesa_core.security import Principal, decode_access_token, has_permission
from fastapi import Depends, Header, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.db.session() as session:
        yield session


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


async def get_principal(
    request: Request,
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None, include_in_schema=False),
) -> Principal:
    settings: Settings = request.app.state.settings
    raw = None
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization.split(" ", 1)[1]
    elif token:
        raw = token
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": {"code": "unauthenticated", "message": "missing bearer token"}},
        )
    try:
        return decode_access_token(raw, settings)
    except Exception as exc:  # noqa: BLE001 - pyjwt raises several subclasses
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": {"code": "invalid_token", "message": str(exc)}},
        ) from exc


def require_permission(permission: str):
    async def dependency(principal: Principal = Depends(get_principal)) -> Principal:
        if not has_permission(principal.role, permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error": {
                        "code": "forbidden",
                        "message": f"role '{principal.role}' lacks permission '{permission}'",
                    }
                },
            )
        return principal

    return dependency


def get_db_handle(request: Request) -> Database:
    return request.app.state.db
