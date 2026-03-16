from __future__ import annotations

from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException

from app.core.config import settings
from app.core.exceptions import (
    http_exception_handler,
    unhandled_exception_handler,
    validation_exception_handler,
)
from app.core.logging import configure_logging
from app.middleware.logging import RequestLoggingMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.middleware.security import SecurityHeadersMiddleware

logger = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifecycle: startup and shutdown hooks."""
    configure_logging()
    logger.info("app.startup", env=settings.app_env, version="0.1.0")

    # Import and initialise core clients
    from app.core.database import engine
    from app.core.redis import init_redis_pool

    await init_redis_pool()
    logger.info("app.redis.connected")

    # Verify DB is reachable
    from sqlalchemy import text

    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    logger.info("app.database.connected")

    yield

    # Shutdown
    logger.info("app.shutdown")
    from app.core.redis import close_redis_pool

    await close_redis_pool()
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Meeting Room Booking API",
        description="Enterprise Meeting Room Booking System",
        version="1.0.0",
        docs_url="/docs" if not settings.is_production else None,
        redoc_url="/redoc" if not settings.is_production else None,
        openapi_url="/openapi.json" if not settings.is_production else None,
        lifespan=lifespan,
    )

    # ── CORS ─────────────────────────────────────────────────────────
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )

    # ── Custom middleware (order matters — outermost first) ───────────
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(RequestLoggingMiddleware)

    # ── Exception handlers ───────────────────────────────────────────
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)

    # ── Routers ──────────────────────────────────────────────────────
    _register_routers(app)

    return app


def _register_routers(app: FastAPI) -> None:
    """Import and include all API routers."""
    from app.routers import (
        admin,
        analytics,
        auth,
        bookings,
        calendar,
        equipment,
        feedback,
        health,
        notifications,
        overrides,
        rooms,
        search,
        sensors,
        websocket,
    )

    prefix = "/api/v1"

    app.include_router(health.router, tags=["health"])                          # /health
    app.include_router(auth.router, prefix=f"{prefix}/auth", tags=["auth"])
    app.include_router(websocket.router, prefix="/ws/v1", tags=["websocket"])
    app.include_router(rooms.router, prefix=f"{prefix}/rooms", tags=["rooms"])
    app.include_router(bookings.router, prefix=f"{prefix}/bookings", tags=["bookings"])
    app.include_router(overrides.router, prefix=f"{prefix}/overrides", tags=["overrides"])
    app.include_router(notifications.router, prefix=f"{prefix}/notifications", tags=["notifications"])
    app.include_router(calendar.router, prefix=f"{prefix}/calendar", tags=["calendar"])
    app.include_router(feedback.router, prefix=f"{prefix}/feedback", tags=["feedback"])
    app.include_router(equipment.router, prefix=f"{prefix}/equipment", tags=["equipment"])
    app.include_router(sensors.router, prefix=f"{prefix}/sensors", tags=["sensors"])
    app.include_router(analytics.router, prefix=f"{prefix}/analytics", tags=["analytics"])
    app.include_router(admin.router, prefix=f"{prefix}/admin", tags=["admin"])
    app.include_router(search.router, prefix=f"{prefix}/search", tags=["search"])


app = create_app()
