import logging

import pytest

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from sanny_crypto.telemetry import DashboardRefreshTelemetryMiddleware


def make_app(api_prefix="/api/v1"):
    app = FastAPI()
    app.add_middleware(
        DashboardRefreshTelemetryMiddleware,
        api_prefix=api_prefix,
    )

    @app.get(f"{api_prefix}/paper/activity")
    async def activity():
        return {"decisions": [{"id": 1}], "analytics": {"count": 1}}

    @app.get(f"{api_prefix}/paper/performance")
    async def performance():
        return JSONResponse({"ok": True}, status_code=503)

    @app.get(f"{api_prefix}/paper/auth/status")
    async def auth_status():
        return {"setup_required": False}

    @app.get(f"{api_prefix}/market/ticker")
    async def ticker():
        return {"price": 1}

    return app


def test_dashboard_refresh_telemetry_records_status_duration_and_actual_body_bytes(caplog):
    client = TestClient(make_app())
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        response = client.get("/api/v1/paper/activity?limit=100")

    assert response.status_code == 200
    record = next(record for record in caplog.records if "dashboard_api_request" in record.message)
    assert "endpoint=/paper/activity" in record.message
    assert "status=200" in record.message
    assert f"response_bytes={len(response.content)}" in record.message
    assert "duration_ms=" in record.message
    assert "limit=100" not in record.message


def test_dashboard_refresh_telemetry_records_error_status(caplog):
    client = TestClient(make_app())
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        response = client.get("/api/v1/paper/performance")

    assert response.status_code == 503
    assert any(
        "endpoint=/paper/performance" in record.message and "status=503" in record.message
        for record in caplog.records
    )


def test_dashboard_refresh_telemetry_excludes_auth_and_unrelated_routes(caplog):
    client = TestClient(make_app())
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        client.get("/api/v1/paper/auth/status")
        client.get("/api/v1/market/ticker")
        client.get("/api/v1/other/paper/activity")

    assert not any("dashboard_api_request" in record.message for record in caplog.records)


def test_dashboard_refresh_telemetry_uses_configured_api_prefix(caplog):
    client = TestClient(make_app(api_prefix="/internal/v2"))
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        response = client.get("/internal/v2/paper/activity")

    assert response.status_code == 200
    assert any(
        "endpoint=/paper/activity" in record.message
        for record in caplog.records
    )


def test_dashboard_refresh_telemetry_does_not_count_body_rejected_by_downstream_send(caplog):
    import asyncio

    from sanny_crypto.telemetry import DashboardRefreshTelemetryMiddleware

    async def app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"payload",
                "more_body": False,
            }
        )

    async def run_request():
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.body":
                raise RuntimeError("downstream send rejected")

        middleware = DashboardRefreshTelemetryMiddleware(app)
        with caplog.at_level(logging.INFO, logger="uvicorn.error"):
            try:
                await middleware(
                    {
                        "type": "http",
                        "method": "GET",
                        "path": "/api/v1/paper/activity",
                        "headers": [],
                        "query_string": b"",
                        "server": ("test", 80),
                        "client": ("127.0.0.1", 1234),
                        "scheme": "http",
                        "http_version": "1.1",
                    },
                    receive,
                    send,
                )
            except RuntimeError as exc:
                assert str(exc) == "downstream send rejected"

    asyncio.run(run_request())
    record = next(
        record for record in caplog.records if "dashboard_api_request" in record.message
    )
    assert "status=200" in record.message
    assert "response_bytes=0" in record.message


def test_dashboard_refresh_telemetry_sums_streamed_response_body_chunks(caplog):
    import asyncio

    async def app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 202,
                "headers": [],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"first-",
                "more_body": True,
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"second",
                "more_body": False,
            }
        )

    async def run_request():
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            return None

        middleware = DashboardRefreshTelemetryMiddleware(app)
        await middleware(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/v1/paper/activity",
                "headers": [],
                "query_string": b"",
                "server": ("test", 80),
                "client": ("127.0.0.1", 1234),
                "scheme": "http",
                "http_version": "1.1",
            },
            receive,
            send,
        )

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        asyncio.run(run_request())

    record = next(
        record for record in caplog.records if "dashboard_api_request" in record.message
    )
    assert "status=202" in record.message
    assert "response_bytes=12" in record.message


def test_dashboard_refresh_telemetry_logs_500_when_app_raises_before_response_start(caplog):
    import asyncio

    import pytest

    async def app(scope, receive, send):
        raise RuntimeError("endpoint failed before response")

    async def run_request():
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            return None

        middleware = DashboardRefreshTelemetryMiddleware(app)
        with pytest.raises(RuntimeError, match="endpoint failed before response"):
            await middleware(
                {
                    "type": "http",
                    "method": "GET",
                    "path": "/api/v1/paper/activity",
                    "headers": [],
                    "query_string": b"",
                    "server": ("test", 80),
                    "client": ("127.0.0.1", 1234),
                    "scheme": "http",
                    "http_version": "1.1",
                },
                receive,
                send,
            )

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        asyncio.run(run_request())

    record = next(
        record for record in caplog.records if "dashboard_api_request" in record.message
    )
    assert "status=500" in record.message
    assert "response_bytes=0" in record.message


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/paper/activity",
        "/api/v1/paper/performance",
        "/api/v1/paper/portfolio",
        "/api/v1/paper/scheduler",
        "/api/v1/paper/shadow-trades",
    ],
)
def test_dashboard_refresh_telemetry_covers_every_configured_refresh_endpoint(path, caplog):
    import asyncio

    async def app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 204,
                "headers": [],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": b"",
                "more_body": False,
            }
        )

    async def run_request():
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            return None

        middleware = DashboardRefreshTelemetryMiddleware(app)
        await middleware(
            {
                "type": "http",
                "method": "GET",
                "path": path,
                "headers": [],
                "query_string": b"",
                "server": ("test", 80),
                "client": ("127.0.0.1", 1234),
                "scheme": "http",
                "http_version": "1.1",
            },
            receive,
            send,
        )

    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        asyncio.run(run_request())

    endpoint = path.removeprefix("/api/v1")
    assert any(
        f"endpoint={endpoint}" in record.message and "status=204" in record.message
        for record in caplog.records
    )
