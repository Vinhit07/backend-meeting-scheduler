"""Health check router — Unit 15 (Module 20)"""
from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()


async def _check_health(extended: bool = False) -> dict:
    results = {}

    # ── Database ────────────────────────────────────────────────────
    try:
        from app.core.database import engine
        from sqlalchemy import text
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        results["database"] = "healthy"
    except Exception as exc:
        results["database"] = f"error: {exc}"

    # ── Redis ────────────────────────────────────────────────────────
    try:
        from app.core.redis import get_redis_client
        redis = await get_redis_client()
        await redis.ping()
        results["redis"] = "healthy"
    except Exception as exc:
        results["redis"] = f"error: {exc}"

    # ── OpenSearch (if enabled) ──────────────────────────────────────
    try:
        from app.core.config import settings
        if settings.opensearch_enabled:
            from opensearchpy import AsyncOpenSearch
            client = AsyncOpenSearch([settings.opensearch_url])
            info = await client.info()
            results["opensearch"] = "healthy"
        else:
            results["opensearch"] = "disabled"
    except Exception as exc:
        results["opensearch"] = f"error: {exc}"

    overall_status = "healthy" if all(
        v in ("healthy", "disabled") for v in results.values()
    ) else "degraded"

    response = {"status": overall_status, "components": results}

    if extended:
        # Extended info for Admin dashboard
        try:
            from app.routers.websocket import _connections
            response["active_ws_connections"] = sum(len(v) for v in _connections.values())
        except Exception:
            response["active_ws_connections"] = "unknown"

    return response


@router.get("/health")
async def public_health():
    """Public health endpoint — checked by infrastructure."""
    return await _check_health(extended=False)
