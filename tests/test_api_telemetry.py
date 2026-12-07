import logging
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from sanny_crypto.api_telemetry import APIRequestTelemetryMiddleware


@pytest.mark.asyncio
async def test_api_telemetry_logs_route_status_duration_and_response_bytes(caplog):
    app = FastAPI()
    app.add_middleware(
        APIRequestTelemetryMiddleware,
        api_prefix="/api/v1",
        logger=logging.getLogger("test.api.telemetry"),
    )

    @app.get("/api/v1/paper/activity")
    async def activity():
        return {"items": ["one", "two"]}

    caplog.set_level(logging.INFO, logger="test.api.telemetry")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/paper/activity?limit=100")

    assert response.status_code == 200
    event = next(record.getMessage() for record in caplog.records if "api_request_telemetry" in record.getMessage())
    assert "method=GET" in event
    assert "route=/api/v1/paper/activity" in event
    assert "status_code=200" in event
    assert f"response_bytes={len(response.content)}" in event
    assert "response_complete=True" in event
    assert "limit" not in event
    assert "?" not in event


@pytest.mark.asyncio
async def test_api_telemetry_records_error_status_without_query_or_cookie(caplog):
    app = FastAPI()
    app.add_middleware(
        APIRequestTelemetryMiddleware,
        api_prefix="/api/v1",
        logger=logging.getLogger("test.api.telemetry"),
    )

    @app.get("/api/v1/paper/private")
    async def private():
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="login required")

    caplog.set_level(logging.INFO, logger="test.api.telemetry")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            "/api/v1/paper/private?token=do-not-log",
            headers={"Cookie": "session=do-not-log"},
        )

    assert response.status_code == 401
    event = next(record.getMessage() for record in caplog.records if "api_request_telemetry" in record.getMessage())
    assert "status_code=401" in event
    assert "do-not-log" not in event
    assert "token" not in event
    assert "Cookie" not in event


@pytest.mark.asyncio
async def test_api_telemetry_ignores_non_api_and_unmatched_routes(caplog):
    app = FastAPI()
    app.add_middleware(
        APIRequestTelemetryMiddleware,
        api_prefix="/api/v1",
        logger=logging.getLogger("test.api.telemetry"),
    )

    @app.get("/dashboard")
    async def dashboard():
        return "ok"

    caplog.set_level(logging.INFO, logger="test.api.telemetry")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.get("/dashboard")
        await client.get("/missing")

    assert not any("api_request_telemetry" in record.getMessage() for record in caplog.records)


@pytest.mark.asyncio
async def test_api_telemetry_marks_unhandled_500_response_size_as_incomplete(caplog):
    app = FastAPI()
    app.add_middleware(
        APIRequestTelemetryMiddleware,
        api_prefix="/api/v1",
        logger=logging.getLogger("test.api.telemetry"),
    )

    @app.get("/api/v1/paper/fails")
    async def fails():
        raise RuntimeError("internal failure")

    caplog.set_level(logging.INFO, logger="test.api.telemetry")
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/paper/fails")

    assert response.status_code == 500
    event = next(
        record.getMessage()
        for record in caplog.records
        if "api_request_telemetry" in record.getMessage()
    )
    assert "status_code=500" in event
    assert "response_bytes=0" in event
    assert "response_complete=False" in event
    assert "internal failure" not in event


@pytest.mark.asyncio
async def test_api_telemetry_counts_only_successfully_sent_response_bytes(caplog):
    logger = logging.getLogger("test.api.telemetry")
    middleware = APIRequestTelemetryMiddleware(
        None,
        api_prefix="/api/v1",
        logger=logger,
    )

    async def app(scope, receive, send):
        scope["route"] = SimpleNamespace(path="/api/v1/paper/send-failure")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({
            "type": "http.response.body",
            "body": b"abc",
            "more_body": True,
        })
        await send({
            "type": "http.response.body",
            "body": b"def",
            "more_body": False,
        })

    middleware.app = app
    sent_messages = []

    async def send(message):
        if message.get("body") == b"def":
            raise OSError("simulated client disconnect")
        sent_messages.append(message)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    caplog.set_level(logging.INFO, logger="test.api.telemetry")
    with pytest.raises(OSError, match="simulated client disconnect"):
        await middleware(
            {"type": "http", "method": "GET"},
            receive,
            send,
        )

    event = next(
        record.getMessage()
        for record in caplog.records
        if "api_request_telemetry" in record.getMessage()
    )
    assert len(sent_messages) == 2
    assert "status_code=200" in event
    assert "response_bytes=3" in event
    assert "response_complete=False" in event
