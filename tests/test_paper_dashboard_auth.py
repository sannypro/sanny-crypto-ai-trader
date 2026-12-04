from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from sanny_crypto.api.paper import router


class FakePaperRepository:
    async def list_recent_auto_entry_decisions(self, *, limit):
        return []

    async def get_auto_entry_decision_analytics(self, *, now_ms, timezone_name, sample_limit):
        return {"local_date": "2026-12-05", "today": {"total_decisions": 0}}


def make_client(password="a-long-test-dashboard-password"):
    app = FastAPI()
    app.state.settings = SimpleNamespace(
        paper_dashboard_token=SecretStr(password) if password else None,
        default_timezone="Asia/Tokyo",
    )
    app.state.paper_ledger_repository = FakePaperRepository()
    app.include_router(router, prefix="/api/v1")
    return TestClient(app, base_url="https://testserver")


def test_dashboard_login_sets_secure_http_only_session_and_activity_accepts_it():
    client = make_client()

    login = client.post(
        "/api/v1/paper/auth/login",
        json={"password": "a-long-test-dashboard-password"},
    )

    assert login.status_code == 200
    assert login.json() == {"authenticated": True}
    set_cookie = login.headers["set-cookie"].lower()
    assert "paper_dashboard_session=" in set_cookie
    assert "httponly" in set_cookie
    assert "secure" in set_cookie
    assert "samesite=strict" in set_cookie
    assert "max-age=604800" in set_cookie

    # The cookie survives a normal page/API refresh without resubmitting the password.
    activity = client.get("/api/v1/paper/activity?limit=1")
    assert activity.status_code == 200
    assert activity.json()["decisions"] == []


def test_dashboard_rejects_wrong_password_and_requires_login():
    client = make_client()

    login = client.post(
        "/api/v1/paper/auth/login",
        json={"password": "incorrect-password"},
    )
    assert login.status_code == 401

    activity = client.get("/api/v1/paper/activity?limit=1")
    assert activity.status_code == 401


def test_dashboard_logout_clears_session_cookie():
    client = make_client()
    client.post(
        "/api/v1/paper/auth/login",
        json={"password": "a-long-test-dashboard-password"},
    )
    assert client.get("/api/v1/paper/activity?limit=1").status_code == 200

    logout = client.post("/api/v1/paper/auth/logout")
    assert logout.status_code == 200
    assert logout.json() == {"authenticated": False}
    assert client.get("/api/v1/paper/activity?limit=1").status_code == 401


def test_dashboard_login_fails_closed_when_password_is_not_configured():
    client = make_client(password="")

    login = client.post(
        "/api/v1/paper/auth/login",
        json={"password": "any-password"},
    )
    assert login.status_code == 503


def test_all_paper_account_read_apis_require_dashboard_login():
    client = make_client()

    assert client.get("/api/v1/paper/activity").status_code == 401
    assert client.get("/api/v1/paper/portfolio").status_code == 401
    assert client.get("/api/v1/paper/scheduler").status_code == 401
    assert client.get("/api/v1/paper/performance").status_code == 401
