from __future__ import annotations

import time
import uuid

import structlog
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = structlog.get_logger()


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Attach structured logging to every request/response cycle."""

    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = str(uuid.uuid4())
        start_time = time.monotonic()

        # Attach request_id to request state for downstream use
        request.state.request_id = request_id

        log = logger.bind(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            client_ip=request.client.host if request.client else "unknown",
        )
        log.info("request.started")

        try:
            response = await call_next(request)
        except Exception as exc:
            log.error("request.unhandled_exception", exc_info=exc)
            raise

        duration_ms = round((time.monotonic() - start_time) * 1000, 2)
        log.info(
            "request.completed",
            status_code=response.status_code,
            duration_ms=duration_ms,
        )

        # Forward request_id in the response
        response.headers["X-Request-ID"] = request_id
        return response
