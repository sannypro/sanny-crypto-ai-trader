"""Privacy-safe ASGI request telemetry for API read-path baselining."""

from __future__ import annotations

import logging
from time import perf_counter_ns
from typing import Any


class APIRequestTelemetryMiddleware:
    """Log bounded request metadata without URLs, headers, or response contents."""

    def __init__(
        self,
        app: Any,
        *,
        api_prefix: str,
        logger: logging.Logger | None = None,
    ) -> None:
        self.app = app
        self.api_prefix = api_prefix.rstrip("/") or "/"
        self.logger = logger or logging.getLogger("uvicorn.error")

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        started_ns = perf_counter_ns()
        status_code = 500
        response_bytes = 0
        response_complete = False

        async def measured_send(message: dict) -> None:
            nonlocal status_code, response_bytes, response_complete
            message_type = message.get("type")
            if message_type == "http.response.start":
                await send(message)
                status_code = int(message.get("status", 500))
                return

            if message_type == "http.response.body":
                # Count only bytes accepted by the ASGI server. A failed send
                # must not be reported as transferred or as a complete response.
                await send(message)
                response_bytes += len(message.get("body", b""))
                if not message.get("more_body", False):
                    response_complete = True
                return

            await send(message)

        try:
            await self.app(scope, receive, measured_send)
        finally:
            route = scope.get("route")
            route_path = getattr(route, "path", None)
            if (
                isinstance(route_path, str)
                and (
                    route_path == self.api_prefix
                    or route_path.startswith(self.api_prefix + "/")
                )
            ):
                duration_ms = (perf_counter_ns() - started_ns) / 1_000_000
                self.logger.info(
                    "api_request_telemetry method=%s route=%s status_code=%d "
                    "duration_ms=%.2f response_bytes=%d response_complete=%s",
                    scope.get("method", "UNKNOWN"),
                    route_path,
                    status_code,
                    duration_ms,
                    response_bytes,
                    response_complete,
                )
