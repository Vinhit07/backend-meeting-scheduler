"""
Core auth dependencies — JWT validation, role enforcement, current user extraction.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from functools import lru_cache
from typing import Annotated

import structlog
from fastapi import Depends, HTTPException, Request, status
from jose import JWTError, jwt

from app.core.config import settings
from app.core.redis import TokenStore, get_redis_client

logger = structlog.get_logger()


async def get_current_user_raw(request: Request) -> dict:
    """Extract and validate JWT; returns decoded claims dict.

    Raises HTTP 401 if token is missing, expired, tampered, or blacklisted.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        raise credentials_exception

    token = auth_header.split(" ", 1)[1]

    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except JWTError:
        raise credentials_exception

    # Check blacklist
    jti = payload.get("jti")
    if jti:
        redis = await get_redis_client()
        token_store = TokenStore(redis)
        if await token_store.check_blacklist(jti):
            raise credentials_exception

    return payload


async def get_current_user(request: Request, db=Depends(lambda: None)) -> "User":
    """Dependency: validates JWT and returns the User ORM object."""
    from app.core.database import get_db
    from app.repositories.user import UserRepository

    payload = await get_current_user_raw(request)
    user_id_str = payload.get("sub")
    if not user_id_str:
        raise HTTPException(status_code=401, detail="Invalid token subject.")

    # We need a DB session here — use a separate session
    from app.core.database import AsyncSessionLocal
    async with AsyncSessionLocal() as session:
        user_repo = UserRepository(session)
        user = await user_repo.get_by_id(uuid.UUID(user_id_str))

    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or inactive.")

    request.state.current_user = user
    return user


def require_roles(allowed_roles: list[str]):
    """Dependency factory: reject with 403 if user's role not in allowed_roles."""
    async def _check(user=Depends(get_current_user)):
        user_role = user.role.name if user.role else "none"
        if user_role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{user_role}' is not permitted to access this resource.",
            )
        return user
    return _check


# Convenience shorthands
require_admin = require_roles(["admin"])
require_admin_or_manager = require_roles(["admin", "manager"])
CurrentUser = Annotated[object, Depends(get_current_user)]
