from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient

from sanny_crypto.api.health import router


class FakeConnection:
    def __init__(self, *, result=1, error=None):
        self.result = result
        self.error = error
        self.queries = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    async def scalar(self, statement):
        self.queries.append(str(statement))
        if self.error is not None:
            raise self.error
        return self.result


class FakeEngine:
    def __init__(self, connection):
        self.connection = connection

    def connect(self):
        return self.connection


def make_app(*, repository=True, connection=None):
    app = FastAPI()
    if repository:
        app.state.market_event_repository = SimpleNamespace(
            engine=FakeEngine(connection or FakeConnection())
        )
    app.include_router(router, prefix="/api/v1")
    return app


@pytest.mark.asyncio
async def test_readiness_reports_database_and_version():
    connection = FakeConnection()
    app = make_app(connection=connection)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/v1/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["database"] == "ok"
    assert connection.queries == ["SELECT 1"]


@pytest.mark.asyncio
async def test_readiness_fails_closed_when_repository_is_missing():
    app = make_app(repository=False)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json()["detail"] == "database_unavailable"


@pytest.mark.asyncio
async def test_readiness_does_not_expose_database_exception_details():
    connection = FakeConnection(error=RuntimeError("private database connection detail"))
    app = make_app(connection=connection)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/v1/ready")

    assert response.status_code == 503
    assert response.json()["detail"] == "database_unavailable"
    assert "private database connection detail" not in response.text


def test_liveness_remains_independent_of_database_state():
    app = make_app(repository=False)
    response = TestClient(app).get("/api/v1/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
