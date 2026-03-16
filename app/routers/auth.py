"""
Authentication module — Unit 4
Endpoints: GET /auth/sso/login, GET /auth/sso/callback, POST /auth/mfa/verify,
           POST /auth/refresh, POST /auth/logout, GET /auth/me
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr

from app.core.config import settings
from app.core.database import get_db
from app.core.redis import TokenStore, get_redis_client
from app.repositories.user import UserRepository
from app.services.auth import AuthService
from app.services.graph import GraphService

router = APIRouter()
logger = structlog.get_logger()


# ── Schemas ──────────────────────────────────────────────────────────────────

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "Bearer"
    expires_in: int


class RefreshRequest(BaseModel):
    refresh_token: str


class MFAVerifyRequest(BaseModel):
    mfa_code: str
    state_token: str  # temporary token issued at callback if MFA required


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    display_name: str
    role: str | None
    hierarchy_level: int
    department: str | None

    model_config = {"from_attributes": True}


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/sso/login")
async def sso_login(request: Request):
    """Redirect user to Azure AD authorization URL."""
    auth_service = AuthService()
    auth_url, state = await auth_service.get_authorization_url()
    return {"auth_url": auth_url, "state": state}


@router.get("/sso/callback")
async def sso_callback(
    code: str,
    state: str,
    request: Request,
    db=Depends(get_db),
):
    """Exchange authorization code for JWT. Handles user upsert and role resolution."""
    redis = await get_redis_client()
    token_store = TokenStore(redis)
    auth_service = AuthService()
    graph_service = GraphService()
    user_repo = UserRepository(db)

    try:
        # Exchange code for tokens via MSAL
        ms_tokens = await auth_service.exchange_code(code, state)

        # Resolve identity from Graph API
        identity = await graph_service.get_user_identity(ms_tokens["access_token"])
        groups = await graph_service.get_user_groups(identity["azure_oid"])
        role = auth_service.resolve_role_from_groups(groups)

        # Upsert user in DB
        user = await user_repo.upsert_from_azure(identity, role)

        # Write login audit
        from app.services.audit import AuditService
        await AuditService(db).log(
            actor_id=user.id,
            action="auth.login",
            entity_type="user",
            entity_id=user.id,
            ip_address=request.client.host if request.client else None,
        )

        # Issue JWT
        access_token, jti, expires_in = auth_service.create_access_token(user)
        refresh_token = auth_service.create_refresh_token()

        # Store refresh token in Redis
        ttl = settings.jwt_refresh_token_expire_days * 86400
        await token_store.store_refresh(str(user.id), refresh_token, ttl)

        logger.info("auth.login.success", user_id=str(user.id), email=user.email)

        return {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": expires_in,
            "refresh_token": refresh_token,
            "user": {
                "id": str(user.id),
                "email": user.email,
                "display_name": user.display_name,
                "role": user.role.name if user.role else None,
            },
        }
    except Exception as exc:
        logger.error("auth.login.failed", error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed. Please try again.",
        )


@router.post("/mfa/verify")
async def mfa_verify(
    payload: MFAVerifyRequest,
    db=Depends(get_db),
):
    """Verify MFA code. Returns full JWT upon success."""
    auth_service = AuthService()
    try:
        user = await auth_service.verify_mfa_and_get_user(payload.state_token, payload.mfa_code, db)
        access_token, _, expires_in = auth_service.create_access_token(user)
        return TokenResponse(access_token=access_token, expires_in=expires_in)
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid MFA code.")


@router.post("/refresh")
async def refresh_token(
    payload: RefreshRequest,
    db=Depends(get_db),
):
    """Rotate refresh token. Issues new access + refresh tokens."""
    redis = await get_redis_client()
    token_store = TokenStore(redis)
    auth_service = AuthService()
    user_repo = UserRepository(db)

    user_id = await auth_service.validate_refresh_token(payload.refresh_token, token_store)
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired refresh token.")

    user = await user_repo.get_by_id(user_id)
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive.")

    access_token, _, expires_in = auth_service.create_access_token(user)
    new_refresh = auth_service.create_refresh_token()
    ttl = settings.jwt_refresh_token_expire_days * 86400
    await token_store.rotate_refresh(str(user.id), new_refresh, ttl)

    return {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "refresh_token": new_refresh,
    }


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    current_user=Depends(lambda: None),  # Will be replaced by real dependency below
    db=Depends(get_db),
):
    """Revoke refresh token and blacklist current JWT."""
    from app.core.auth import get_current_user_raw
    token_data = await get_current_user_raw(request)
    if not token_data:
        return Response(status_code=204)

    redis = await get_redis_client()
    token_store = TokenStore(redis)

    # Blacklist the current JWT (by JTI)
    remaining_seconds = max(0, int(token_data["exp"] - datetime.now(timezone.utc).timestamp()))
    await token_store.blacklist_jwt(token_data["jti"], remaining_seconds)
    await token_store.revoke_refresh(token_data["sub"])

    from app.services.audit import AuditService
    await AuditService(db).log(
        actor_id=uuid.UUID(token_data["sub"]),
        action="auth.logout",
        entity_type="user",
        entity_id=uuid.UUID(token_data["sub"]),
    )

    return Response(status_code=204)


@router.get("/me", response_model=UserOut)
async def get_me(db=Depends(get_db), request: Request = None):
    """Return current authenticated user profile."""
    from app.core.auth import get_current_user_raw
    from app.repositories.user import UserRepository

    token_data = await get_current_user_raw(request)
    user_repo = UserRepository(db)
    user = await user_repo.get_by_id(uuid.UUID(token_data["sub"]))
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role.name if user.role else None,
        hierarchy_level=user.role.hierarchy_level if user.role else 0,
        department=user.department,
    )
