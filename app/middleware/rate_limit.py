from __future__ import annotations

import time

import structlog
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.config import settings
from app.core.redis import get_redis_client

logger = structlog.get_logger()


def _rate_limit_for_path(path: str) -> int:
    """Return requests-per-minute limit based on the endpoint path."""
    if path.startswith("/api/v1/auth"):
        return settings.rate_limit_auth
    if path.startswith("/api/v1/webhooks") or path.startswith("/webhooks"):
        return settings.rate_limit_webhooks
    return settings.rate_limit_default


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Sliding-window rate limiter backed by Redis.

    Key format: ``rate:{client_key}:{path_prefix}:{window_minute}``
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        redis = await get_redis_client()
        limit = _rate_limit_for_path(request.url.path)

        # Prefer authenticated user id; fall back to IP
        client_key: str = getattr(
            getattr(request.state, "current_user", None), "id", None
        ) or (request.client.host if request.client else "unknown")

        # Bucket by 1-minute windows
        window = int(time.time() // 60)
        bucket_key = f"rate:{client_key}:{request.url.path.split('/')[3] if len(request.url.path.split('/')) > 3 else 'root'}:{window}"

        count = await redis.incr(bucket_key)
        if count == 1:
            await redis.expire(bucket_key, 120)  # 2-minute TTL for safety

        if count > limit:
            logger.warning(
                "rate_limit.exceeded",
                client=client_key,
                path=request.url.path,
                count=count,
                limit=limit,
            )
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "RATE_LIMIT_EXCEEDED",
                        "message": "Too many requests. Please slow down.",
                        "details": {"limit": limit, "window_seconds": 60},
                    }
                },
                headers={"Retry-After": "60"},
            )

        return await call_next(request)
