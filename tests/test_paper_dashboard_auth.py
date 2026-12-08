from types import SimpleNamespace

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from pydantic import SecretStr

from sanny_crypto.api.paper import _ensure_dashboard_credentials, router


class FakePaperRepository:
    def __init__(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.page_calls = []
        self.detail_calls = []
        self.analytics_calls = 0

    async def list_auto_entry_decision_page(
        self, *, limit, before_generated_at_ms=None, before_audit_id=None,
    ):
        self.page_calls.append((limit, before_generated_at_ms, before_audit_id))
        if before_generated_at_ms is None:
            return {
                "decisions": [{"audit_id": "a" * 32, "generated_at_ms": 200}],
                "has_more": True,
                "next_cursor": {"generated_at_ms": 200, "audit_id": "a" * 32},
            }
        return {
            "decisions": [{"audit_id": "b" * 32, "generated_at_ms": 100}],
            "has_more": False,
            "next_cursor": None,
        }

    async def list_recent_auto_entry_decisions(self, *, limit):
        return []

    async def get_auto_entry_decision_detail(self, audit_id):
        self.detail_calls.append(audit_id)
        if audit_id == "a" * 32:
            return {"audit_id": audit_id, "gemini_assessments_json": [{"thesis": "private"}]}
        return None

    async def get_auto_entry_decision_analytics(self, *, now_ms, timezone_name, sample_limit):
        self.analytics_calls += 1
        assert sample_limit == 100
        return {"local_date": "2026-12-05", "today": {"total_decisions": 0}}


TEST_BOOTSTRAP_TOKEN = "test-bootstrap-token-that-is-at-least-32-characters"
TEST_RECOVERY_TOKEN = "test-dashboard-recovery-token-that-is-32-characters"


def make_client(*, setup_token=TEST_BOOTSTRAP_TOKEN, recovery_token=TEST_RECOVERY_TOKEN):
    app = FastAPI()
    repository = FakePaperRepository()
    app.state.settings = SimpleNamespace(
        default_timezone="Asia/Tokyo",
        paper_dashboard_setup_token=SecretStr(setup_token) if setup_token else None,
        paper_dashboard_token=SecretStr(recovery_token) if recovery_token else None,
    )
    app.state.paper_ledger_repository = repository
    app.include_router(router, prefix="/api/v1")
    return TestClient(app, base_url="https://testserver")


def create_password(client, password="a-long-test-dashboard-password", *, setup_token=TEST_BOOTSTRAP_TOKEN):
    headers = {"X-Dashboard-Setup-Token": setup_token} if setup_token else {}
    return client.post(
        "/api/v1/paper/auth/setup",
        json={"password": password},
        headers=headers,
    )


def test_first_time_setup_requires_configured_bootstrap_token():
    client = make_client()
    assert client.get("/api/v1/paper/auth/status").json() == {"setup_required": True}
    denied = create_password(client, setup_token="")
    assert denied.status_code == 403
    setup = create_password(client)
    assert setup.status_code == 200
    assert setup.json() == {"authenticated": True, "password_created": True}
    cookie = setup.headers["set-cookie"].lower()
    assert "paper_dashboard_session=" in cookie
    assert "httponly" in cookie and "secure" in cookie and "samesite=strict" in cookie
    assert client.get("/api/v1/paper/auth/status").json() == {"setup_required": False}
    assert client.get("/api/v1/paper/activity?limit=1").status_code == 200


def test_first_time_setup_rejects_wrong_bootstrap_token():
    client = make_client()
    denied = create_password(
        client,
        setup_token="wrong-bootstrap-token-that-is-long-enough",
    )
    assert denied.status_code == 403


def test_first_time_setup_rejects_missing_server_configuration():
    client = make_client(setup_token=None)
    denied = create_password(client)
    assert denied.status_code == 403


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


def test_recovery_token_rotates_password_and_invalidates_old_password():
    client = make_client()
    assert create_password(client).status_code == 200
    client.post("/api/v1/paper/auth/logout")

    denied = client.post(
        "/api/v1/paper/auth/recover",
        json={"password": "a-new-long-dashboard-password"},
        headers={"X-Dashboard-Recovery-Token": "incorrect-recovery-token-that-is-long"},
    )
    assert denied.status_code == 403

    recovered = client.post(
        "/api/v1/paper/auth/recover",
        json={"password": "a-new-long-dashboard-password"},
        headers={"X-Dashboard-Recovery-Token": TEST_RECOVERY_TOKEN},
    )
    assert recovered.status_code == 200
    assert recovered.json() == {"authenticated": True, "password_reset": True}
    assert client.get("/api/v1/paper/activity?limit=1").status_code == 200

    client.post("/api/v1/paper/auth/logout")
    old_password = client.post(
        "/api/v1/paper/auth/login",
        json={"password": "a-long-test-dashboard-password"},
    )
    assert old_password.status_code == 401
    new_password = client.post(
        "/api/v1/paper/auth/login",
        json={"password": "a-new-long-dashboard-password"},
    )
    assert new_password.status_code == 200


def test_recovery_requires_configured_recovery_token():
    client = make_client(recovery_token=None)
    assert create_password(client).status_code == 200
    denied = client.post(
        "/api/v1/paper/auth/recover",
        json={"password": "a-new-long-dashboard-password"},
        headers={"X-Dashboard-Recovery-Token": TEST_RECOVERY_TOKEN},
    )
    assert denied.status_code == 403


def test_logout_clears_session_and_private_apis_require_login():
    client = make_client()
    create_password(client)
    assert client.get("/api/v1/paper/activity").status_code == 200
    client.post("/api/v1/paper/auth/logout")
    assert client.get("/api/v1/paper/activity").status_code == 401
    assert client.get("/api/v1/paper/portfolio").status_code == 401
    assert client.get("/api/v1/paper/scheduler").status_code == 401
    assert client.get("/api/v1/paper/performance").status_code == 401


@pytest.mark.asyncio
async def test_postgres_dashboard_credentials_are_private_and_initialized_once():
    from types import SimpleNamespace

    class FakeConnection:
        dialect = SimpleNamespace(name="postgresql")

        def __init__(self):
            self.statements = []

        async def execute(self, statement):
            self.statements.append(str(statement))

    class BeginContext:
        def __init__(self, connection):
            self.connection = connection

        async def __aenter__(self):
            return self.connection

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeEngine:
        def __init__(self):
            self.connection = FakeConnection()
            self.begin_calls = 0

        def begin(self):
            self.begin_calls += 1
            return BeginContext(self.connection)

    engine = FakeEngine()
    app = SimpleNamespace(state=SimpleNamespace(
        paper_ledger_repository=SimpleNamespace(engine=engine)
    ))
    request = SimpleNamespace(app=app)

    await _ensure_dashboard_credentials(request)
    await _ensure_dashboard_credentials(request)

    sql = "\\n".join(engine.connection.statements).lower()
    assert "create table if not exists public.paper_dashboard_credentials" in sql
    assert "enable row level security" in sql
    assert "revoke all privileges on table public.paper_dashboard_credentials" in sql
    assert "from anon, authenticated, public" in sql
    assert engine.begin_calls == 1


def test_dashboard_login_is_rate_limited_after_repeated_failures():
    client = make_client()
    assert create_password(client).status_code == 200
    client.post("/api/v1/paper/auth/logout")

    for _ in range(4):
        response = client.post(
            "/api/v1/paper/auth/login",
            json={"password": "incorrect-dashboard-password"},
        )
        assert response.status_code == 401

    blocked = client.post(
        "/api/v1/paper/auth/login",
        json={"password": "incorrect-dashboard-password"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0
    assert blocked.json()["detail"] == (
        "Too many dashboard authentication attempts. Try again later."
    )


def test_repeated_dashboard_setup_claims_are_rate_limited():
    client = make_client()
    assert create_password(client).status_code == 200
    for _ in range(4):
        response = create_password(client, password="another-long-dashboard-password")
        assert response.status_code == 409
    blocked = create_password(client, password="another-long-dashboard-password")
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0



def test_activity_endpoint_returns_keyset_cursor_and_omits_repeated_analytics_on_older_pages():
    client = make_client()
    assert create_password(client).status_code == 200
    repository = client.app.state.paper_ledger_repository

    first = client.get("/api/v1/paper/activity?limit=1")
    assert first.status_code == 200
    first_body = first.json()
    assert first_body["has_more"] is True
    assert first_body["next_cursor"] == {"generated_at_ms": 200, "audit_id": "a" * 32}
    assert first_body["analytics"]["today"]["total_decisions"] == 0
    assert repository.page_calls[-1] == (1, None, None)
    assert repository.analytics_calls == 1

    older = client.get(
        "/api/v1/paper/activity?limit=1&before_generated_at_ms=200&before_audit_id=" + "a" * 32
    )
    assert older.status_code == 200
    assert older.json()["decisions"][0]["audit_id"] == "b" * 32
    assert older.json()["has_more"] is False
    assert older.json()["next_cursor"] is None
    assert older.json()["analytics"] is None
    assert repository.page_calls[-1] == (1, 200, "a" * 32)
    assert repository.analytics_calls == 1


def test_activity_detail_endpoint_requires_auth_and_returns_only_requested_audit():
    client = make_client()
    audit_id = "a" * 32
    assert client.get(f"/api/v1/paper/activity/{audit_id}").status_code == 401
    assert create_password(client).status_code == 200

    detail = client.get(f"/api/v1/paper/activity/{audit_id}")
    assert detail.status_code == 200
    assert detail.json()["decision"]["audit_id"] == audit_id
    assert detail.json()["decision"]["gemini_assessments_json"][0]["thesis"] == "private"
    assert client.app.state.paper_ledger_repository.detail_calls == [audit_id]

    assert client.get(f"/api/v1/paper/activity/{'b' * 32}").status_code == 404
    assert client.get("/api/v1/paper/activity/not-an-id").status_code == 422


def test_activity_endpoint_rejects_incomplete_or_malformed_cursor():
    client = make_client()
    assert create_password(client).status_code == 200
    partial = client.get("/api/v1/paper/activity?before_generated_at_ms=200")
    malformed = client.get(
        "/api/v1/paper/activity?before_generated_at_ms=200&before_audit_id=" + "z" * 32
    )
    assert partial.status_code == 422
    assert malformed.status_code == 422
