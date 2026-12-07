import logging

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
