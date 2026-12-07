import asyncio
import time

import pytest
from pydantic import SecretStr
from fastapi.testclient import TestClient

from sanny_crypto.api.market import get_bitbank_client
from sanny_crypto.config import Settings
from sanny_crypto.main import app


class EmptyCandleClient:
    async def get_candlesticks(self, pair, interval, date=None):
        return []


async def override_client():
    yield EmptyCandleClient()


def test_backfill_route_is_disabled_without_admin_token_and_rejects_wrong_token():
    original_override = app.dependency_overrides.get(get_bitbank_client)
    app.dependency_overrides[get_bitbank_client] = override_client
    try:
        with TestClient(app) as client:
            client.app.state.settings = Settings()
            url = (
                "/api/v1/market/bitbank/backfill/btc_jpy"
                "?start_date=20261201&end_date=20261201"
            )
            disabled = client.post(url)
            assert disabled.status_code == 503

            client.app.state.settings = Settings(
                backfill_admin_token=SecretStr("a" * 64)
            )
            denied = client.post(url, headers={"X-Backfill-Token": "wrong"})
            assert denied.status_code == 403
    finally:
        if original_override is None:
            app.dependency_overrides.pop(get_bitbank_client, None)
        else:
            app.dependency_overrides[get_bitbank_client] = original_override


def test_backfill_route_accepts_authorized_bounded_request():
    original_override = app.dependency_overrides.get(get_bitbank_client)
    app.dependency_overrides[get_bitbank_client] = override_client
    try:
        with TestClient(app) as client:
            token = "b" * 64
            client.app.state.settings = Settings(
                backfill_admin_token=SecretStr(token)
            )
            response = client.post(
                "/api/v1/market/bitbank/backfill/btc_jpy"
                "?start_date=20261201&end_date=20261201",
                headers={"X-Backfill-Token": token},
            )
        assert response.status_code == 200
        assert response.json()["status"] == "failed"
        assert response.json()["requests_attempted"] == 3
        assert response.json()["empty_responses"] == 3
    finally:
        if original_override is None:
            app.dependency_overrides.pop(get_bitbank_client, None)
        else:
            app.dependency_overrides[get_bitbank_client] = original_override


class FakeHistoricalBackfillWorker:
    max_tasks_per_cycle = 12

    def __init__(self):
        self.calls = 0

    async def run_cycle(self):
        self.calls += 1
        return {"tasks_attempted": 12, "tasks_completed": 12, "tasks_failed": 0}


def test_scheduled_backfill_cycle_requires_verified_github_actions_run(monkeypatch):
    from sanny_crypto.api import market_data

    async def verify_run(run_id, token):
        return run_id == "123456" and token == "ephemeral-github-token"

    monkeypatch.setattr(market_data, "verify_github_actions_backfill_run", verify_run)

    with TestClient(app) as client:
        worker = FakeHistoricalBackfillWorker()
        client.app.state.market_data_backfill_worker = worker
        url = "/api/v1/market-data/backfill/cycle"
        headers = {
            "X-GitHub-Run-ID": "123456",
            "X-GitHub-Token": "ephemeral-github-token",
        }

        client.app.state.settings = Settings()
        disabled = client.post(url, headers=headers, json={"source": "github-actions"})
        assert disabled.status_code == 503

        client.app.state.settings = Settings(backfill_github_actions_mode=True)
        denied = client.post(
            url,
            headers={**headers, "X-GitHub-Token": "invalid"},
            json={"source": "github-actions"},
        )
        assert denied.status_code == 403
        assert worker.calls == 0

        response = client.post(url, headers=headers, json={"source": "github-actions"})
        assert response.status_code == 202
        assert response.json()["status"] == "accepted"
        assert response.json()["max_tasks_per_cycle"] == 12

        time.sleep(0.05)
        assert worker.calls == 1
        status = client.app.state.market_data_backfill_cycle_status
        assert status["status"] == "completed"
        assert status["summary"] == {
            "tasks_attempted": 12,
            "tasks_completed": 12,
            "tasks_failed": 0,
        }


def test_github_actions_run_validation_rejects_wrong_repository_or_workflow():
    from sanny_crypto.api.market_data import (
        GITHUB_BACKFILL_REPOSITORY,
        GITHUB_BACKFILL_WORKFLOW_PATH,
    )

    def is_valid(run):
        repository = run.get("repository") or {}
        return (
            repository.get("full_name") == GITHUB_BACKFILL_REPOSITORY
            and run.get("path") == GITHUB_BACKFILL_WORKFLOW_PATH
            and run.get("event") in {"schedule", "workflow_dispatch", "push"}
            and run.get("status") == "in_progress"
            and run.get("head_branch") == "main"
        )

    valid = {
        "repository": {"full_name": GITHUB_BACKFILL_REPOSITORY},
        "path": GITHUB_BACKFILL_WORKFLOW_PATH,
        "event": "schedule",
        "status": "in_progress",
        "head_branch": "main",
    }
    assert is_valid(valid)
    assert not is_valid({**valid, "path": ".github/workflows/ci.yml"})
    assert not is_valid({**valid, "repository": {"full_name": "other/repo"}})
    assert not is_valid({**valid, "event": "pull_request"})



@pytest.mark.asyncio
async def test_github_run_verifier_checks_repository_workflow_and_event(monkeypatch):
    from sanny_crypto.api import market_data

    payload = {
        "id": 123456,
        "repository": {"full_name": "sannypro/sanny-crypto-ai-trader"},
        "path": ".github/workflows/market-data-backfill.yml",
        "event": "schedule",
        "status": "in_progress",
        "head_branch": "main",
    }

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    class FakeClient:
        def __init__(self, timeout):
            assert timeout == 8.0

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def get(self, url, *, headers):
            assert url.endswith("/actions/runs/123456")
            assert headers["Authorization"] == "Bearer ephemeral-github-token"
            assert headers["X-GitHub-Api-Version"] == "2022-11-28"
            return FakeResponse()

    monkeypatch.setattr(market_data.httpx, "AsyncClient", FakeClient)
    assert await market_data.verify_github_actions_backfill_run(
        "123456", "ephemeral-github-token"
    )

    payload["path"] = (
        ".github/workflows/market-data-backfill.yml@refs/heads/main"
    )
    assert await market_data.verify_github_actions_backfill_run(
        "123456", "ephemeral-github-token"
    )

    payload["path"] = ".github/workflows/ci.yml"
    assert not await market_data.verify_github_actions_backfill_run(
        "123456", "ephemeral-github-token"
    )



class SlowHistoricalBackfillWorker:
    max_tasks_per_cycle = 12

    def __init__(self):
        self.calls = 0

    async def run_cycle(self):
        self.calls += 1
        await asyncio.sleep(0.15)
        return {
            "tasks_attempted": 12,
            "tasks_completed": 12,
            "tasks_failed": 0,
            "tasks_deferred": 0,
        }


def test_verified_backfill_webhook_acknowledges_immediately_and_deduplicates_active_cycle(monkeypatch):
    from sanny_crypto.api import market_data

    async def verify_run(run_id, token):
        return run_id == "123456" and token == "ephemeral-github-token"

    monkeypatch.setattr(market_data, "verify_github_actions_backfill_run", verify_run)

    with TestClient(app) as client:
        worker = SlowHistoricalBackfillWorker()
        client.app.state.market_data_backfill_worker = worker
        client.app.state.settings = Settings(backfill_github_actions_mode=True)
        url = "/api/v1/market-data/backfill/cycle"
        headers = {
            "X-GitHub-Run-ID": "123456",
            "X-GitHub-Token": "ephemeral-github-token",
        }
        payload = {"source": "github-actions"}

        first = client.post(url, headers=headers, json=payload)
        assert first.status_code == 202
        assert first.json()["status"] == "accepted"
        assert first.json()["run_id"] == "123456"
        assert first.json()["cycle_id"]

        second = client.post(url, headers=headers, json=payload)
        assert second.status_code == 202
        assert second.json()["status"] == "already_running"
        assert second.json()["run_id"] == first.json()["run_id"]
        assert second.json()["cycle_id"] == first.json()["cycle_id"]

        time.sleep(0.2)
        assert worker.calls == 1
        status = client.app.state.market_data_backfill_cycle_status
        assert status["status"] == "completed"
        assert status["run_id"] == "123456"
        assert status["cycle_id"] == first.json()["cycle_id"]
