from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

from sanny_crypto.api.paper import router


class FakePaperRepository:
    def __init__(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    async def list_recent_auto_entry_decisions(self, *, limit):
        return []

    async def get_auto_entry_decision_analytics(self, *, now_ms, timezone_name, sample_limit):
        return {"local_date": "2026-12-05", "today": {"total_decisions": 0}}


def make_client():
    app = FastAPI()
    repository = FakePaperRepository()
    app.state.settings = SimpleNamespace(default_timezone="Asia/Tokyo")
    app.state.paper_ledger_repository = repository
    app.include_router(router, prefix="/api/v1")
    return TestClient(app, base_url="https://testserver")


def create_password(client, password="a-long-test-dashboard-password"):
    return client.post("/api/v1/paper/auth/setup", json={"password": password})


def test_first_time_setup_creates_password_and_secure_session():
    client = make_client()
    assert client.get("/api/v1/paper/auth/status").json() == {"setup_required": True}
    setup = create_password(client)
    assert setup.status_code == 200
    assert setup.json() == {"authenticated": True, "password_created": True}
    cookie = setup.headers["set-cookie"].lower()
    assert "paper_dashboard_session=" in cookie
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert client.get("/api/v1/paper/auth/status").json() == {"setup_required": False}
    assert client.get("/api/v1/paper/activity?limit=1").status_code == 200


def test_password_setup_is_one_time_and_password_must_be_long_enough():
    client = make_client()
    assert client.post("/api/v1/paper/auth/setup", json={"password": "short"}).status_code == 422
    assert create_password(client).status_code == 200
    second = create_password(client, "another-long-test-password")
    assert second.status_code == 409


def test_login_accepts_user_created_password_and_rejects_wrong_password():
    client = make_client()
    create_password(client)
    client.post("/api/v1/paper/auth/logout")
    wrong = client.post("/api/v1/paper/auth/login", json={"password": "incorrect-password"})
    assert wrong.status_code == 401
    correct = client.post(
        "/api/v1/paper/auth/login",
        json={"password": "a-long-test-dashboard-password"},
    )
    assert correct.status_code == 200
    assert client.get("/api/v1/paper/activity?limit=1").status_code == 200


def test_logout_clears_session_and_private_apis_require_login():
    client = make_client()
    create_password(client)
    assert client.get("/api/v1/paper/activity").status_code == 200
    client.post("/api/v1/paper/auth/logout")
    assert client.get("/api/v1/paper/activity").status_code == 401
    assert client.get("/api/v1/paper/portfolio").status_code == 401
    assert client.get("/api/v1/paper/scheduler").status_code == 401
    assert client.get("/api/v1/paper/performance").status_code == 401
