from __future__ import annotations

from aesa_core.models import Tenant, User
from aesa_core.schemas import LoginIn, MeOut, TokenOut
from aesa_core.security import (
    Principal,
    create_access_token,
    decode_access_token,
    permissions_for,
    verify_password,
)
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import get_db, get_principal
from ..seed import DEMO_USERS

router = APIRouter(prefix="/auth", tags=["auth"])


def _me(principal: Principal) -> MeOut:
    return MeOut(
        user_id=principal.user_id,
        tenant_id=principal.tenant_id,
        email=principal.email,
        full_name=principal.full_name,
        role=principal.role,
        locale=principal.locale,
        permissions=sorted(permissions_for(principal.role)),
    )


@router.post("/login", response_model=TokenOut)
async def login(
    body: LoginIn,
    session: AsyncSession = Depends(get_db),
    request: Request = None,
):
    settings = request.app.state.settings
    email = body.email.strip().lower()
    user = (
        await session.execute(select(User).where(func.lower(User.email) == email).limit(1))
    ).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "error": {"code": "invalid_credentials", "message": "invalid e-mail or password"}
            },
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": {"code": "user_disabled", "message": "user is disabled"}},
        )
    tenant = await session.get(Tenant, user.tenant_id)
    principal = Principal(
        user_id=user.id,
        tenant_id=user.tenant_id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        locale=user.locale,
    )
    token, expires_in = create_access_token(principal, settings)
    response = TokenOut(access_token=token, expires_in=expires_in, user=_me(principal))
    if settings.demo_mode and tenant is not None:
        response.user.email = user.email
    return response


@router.get("/me", response_model=MeOut)
async def me(principal: Principal = Depends(get_principal)):
    return _me(principal)


@router.get("/demo-users")
async def demo_users(request: Request, session: AsyncSession = Depends(get_db)):
    settings = request.app.state.settings
    if not settings.demo_mode:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error": {"code": "not_found", "message": "demo mode is disabled"}},
        )
    tenants = {
        tenant.id: tenant.slug for tenant in (await session.execute(select(Tenant))).scalars().all()
    }
    return {
        "demo_mode": True,
        "password": settings.demo_password,
        "users": [
            {
                "email": user["email"],
                "full_name": user["full_name"],
                "role": user["role"],
                "tenant": tenants.get(user["tenant"], "unknown"),
                "locale": user["locale"],
            }
            for user in DEMO_USERS
        ],
    }


@router.get("/session-check")
async def session_check(principal: Principal = Depends(get_principal)):
    return {"valid": True, "role": principal.role, "tenant_id": principal.tenant_id}


__all__ = ["router", "decode_access_token"]
