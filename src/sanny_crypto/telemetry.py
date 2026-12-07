"""Low-cardinality, privacy-safe telemetry for dashboard refresh API responses."""

import logging
import time
from collections.abc import Awaitable, Callable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

LOGGER = logging.getLogger("uvicorn.error")
DASHBOARD_REFRESH_ENDPOINTS = frozenset(
    {
        "/paper/activity",
        "/paper/performance",
        "/paper/portfolio",
        "/paper/scheduler",
        "/paper/shadow-trades",
    }
)


class DashboardRefreshTelemetryMiddleware:
    """Log request count, status, duration and bytes for the five refresh endpoints.

    Deliberately excludes authentication routes, query strings, headers, cookies,
    client addresses, response bodies and all non-dashboard API traffic.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        endpoint = next(
            (
                candidate
                for candidate in DASHBOARD_REFRESH_ENDPOINTS
                if path.endswith(candidate)
            ),
            None,
        )
        if endpoint is None or not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status_code = 500
        response_bytes = 0

        async def measured_send(message: Message) -> None:
            nonlocal status_code, response_bytes
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            elif message["type"] == "http.response.body":
                response_bytes += len(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, measured_send)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            LOGGER.info(
                "dashboard_api_request endpoint=%s status=%d duration_ms=%.2f "
                "response_bytes=%d",
                endpoint,
                status_code,
                duration_ms,
                response_bytes,
            )
