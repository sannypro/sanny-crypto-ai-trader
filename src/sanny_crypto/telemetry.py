"""Low-cardinality, privacy-safe telemetry for dashboard refresh API responses."""

import logging
import time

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

    def __init__(self, app: ASGIApp, *, api_prefix: str = "/api/v1") -> None:
        self.app = app
        self.api_prefix = api_prefix.rstrip("/")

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
                if path == f"{self.api_prefix}{candidate}"
            ),
            None,
        )
        if endpoint is None:
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status_code = 500
        response_bytes = 0

        async def measured_send(message: Message) -> None:
            nonlocal status_code, response_bytes
            # Count only messages accepted by the downstream ASGI server.
            await send(message)
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            elif message["type"] == "http.response.body":
                response_bytes += len(message.get("body", b""))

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
