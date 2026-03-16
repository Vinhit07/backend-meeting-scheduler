from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any

import redis.asyncio as aioredis
import structlog

from app.core.config import settings

logger = structlog.get_logger()

_redis_pool: aioredis.Redis | None = None


async def init_redis_pool() -> None:
    global _redis_pool
    _redis_pool = aioredis.from_url(
        settings.redis_url,
        encoding="utf-8",
        decode_responses=True,
        max_connections=20,
    )


async def close_redis_pool() -> None:
    global _redis_pool
    if _redis_pool:
        await _redis_pool.aclose()
        _redis_pool = None


async def get_redis_client() -> aioredis.Redis:
    if _redis_pool is None:
        raise RuntimeError("Redis pool not initialised. Call init_redis_pool() first.")
    return _redis_pool


# ─────────────────────────────────────────────────────────────────────────────
# Cache Helper
# ─────────────────────────────────────────────────────────────────────────────

class CacheHelper:
    def __init__(self, redis: aioredis.Redis) -> None:
        self._r = redis

    async def get(self, key: str) -> Any | None:
        raw = await self._r.get(key)
        if raw is None:
            return None
        return json.loads(raw)

    async def set(self, key: str, value: Any, ttl_seconds: int = 300) -> None:
        await self._r.set(key, json.dumps(value, default=str), ex=ttl_seconds)

    async def delete(self, key: str) -> None:
        await self._r.delete(key)

    async def invalidate_pattern(self, pattern: str) -> int:
        """Delete all keys matching a glob pattern. Returns number deleted."""
        keys = await self._r.keys(pattern)
        if keys:
            return await self._r.delete(*keys)
        return 0


# ─────────────────────────────────────────────────────────────────────────────
# Lock Helper
# ─────────────────────────────────────────────────────────────────────────────

class LockAcquisitionError(Exception):
    """Raised when a Redis lock cannot be acquired."""


class LockHelper:
    def __init__(self, redis: aioredis.Redis) -> None:
        self._r = redis

    @asynccontextmanager
    async def acquire(self, lock_key: str, ttl_ms: int = 5000):
        """Async context manager that acquires a Redis SET NX PX lock.

        Raises LockAcquisitionError if the lock is already held.
        """
        acquired = await self._r.set(
            f"lock:{lock_key}", "1", nx=True, px=ttl_ms
        )
        if not acquired:
            raise LockAcquisitionError(
                f"Could not acquire lock for '{lock_key}'. Resource is currently locked."
            )
        try:
            yield
        finally:
            await self._r.delete(f"lock:{lock_key}")


# ─────────────────────────────────────────────────────────────────────────────
# Idempotency Helper
# ─────────────────────────────────────────────────────────────────────────────

class IdempotencyHelper:
    """Ensures webhook or API calls are processed exactly once."""

    def __init__(self, redis: aioredis.Redis) -> None:
        self._r = redis

    async def check_and_set(
        self, key: str, response_body: Any, ttl_seconds: int = 86400
    ) -> tuple[bool, Any]:
        """Check if key was already processed.

        Returns:
            (is_new, cached_response):
                - is_new=True → first time seeing this key; response cached.
                - is_new=False → key already exists; returns previous response.
        """
        idempotency_key = f"idempotent:{key}"
        existing = await self._r.get(idempotency_key)
        if existing is not None:
            return False, json.loads(existing)
        await self._r.set(
            idempotency_key,
            json.dumps(response_body, default=str),
            ex=ttl_seconds,
        )
        return True, response_body


# ─────────────────────────────────────────────────────────────────────────────
# Token Store
# ─────────────────────────────────────────────────────────────────────────────

class TokenStore:
    """Manages all JWT-related Redis token operations."""

    def __init__(self, redis: aioredis.Redis) -> None:
        self._r = redis

    # ── One-Time Tokens (WebSocket auth) ─────────────────────────────
    async def store_ott(self, ott: str, user_id: str, ttl_seconds: int = 60) -> None:
        await self._r.set(f"ott:{ott}", user_id, ex=ttl_seconds)

    async def consume_ott(self, ott: str) -> str | None:
        """Atomically GET + DELETE. Returns user_id or None if invalid/expired."""
        return await self._r.getdel(f"ott:{ott}")

    # ── JWT Blacklist ─────────────────────────────────────────────────
    async def blacklist_jwt(self, jti: str, expire_seconds: int) -> None:
        await self._r.set(f"blacklist:{jti}", "1", ex=expire_seconds)

    async def check_blacklist(self, jti: str) -> bool:
        return await self._r.exists(f"blacklist:{jti}") == 1  # type: ignore[return-value]

    # ── Refresh Tokens ────────────────────────────────────────────────
    async def store_refresh(
        self, user_id: str, refresh_token: str, ttl_seconds: int
    ) -> None:
        await self._r.set(f"refresh:{user_id}", refresh_token, ex=ttl_seconds)

    async def get_refresh(self, user_id: str) -> str | None:
        return await self._r.get(f"refresh:{user_id}")

    async def rotate_refresh(
        self, user_id: str, new_token: str, ttl_seconds: int
    ) -> None:
        await self._r.set(f"refresh:{user_id}", new_token, ex=ttl_seconds)

    async def revoke_refresh(self, user_id: str) -> None:
        await self._r.delete(f"refresh:{user_id}")
