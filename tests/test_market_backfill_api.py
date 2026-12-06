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
    def __init__(self):
        self.calls = 0

    async def run_cycle(self):
        self.calls += 1
        return {"tasks_attempted": 12, "tasks_completed": 12, "tasks_failed": 0}


def test_scheduled_backfill_cycle_requires_admin_token_and_runs_one_bounded_batch():
    with TestClient(app) as client:
        worker = FakeHistoricalBackfillWorker()
        client.app.state.market_data_backfill_worker = worker
        url = "/api/v1/market-data/backfill/cycle"

        client.app.state.settings = Settings()
        disabled = client.post(url, headers={"X-Backfill-Token": "x" * 64})
        assert disabled.status_code == 503

        token = "c" * 64
        client.app.state.settings = Settings(
            backfill_admin_token=SecretStr(token)
        )
        denied = client.post(url, headers={"X-Backfill-Token": "wrong"})
        assert denied.status_code == 403
        assert worker.calls == 0

        response = client.post(url, headers={"X-Backfill-Token": token})
        assert response.status_code == 200
        assert response.json() == {
            "status": "completed",
            "summary": {
                "tasks_attempted": 12,
                "tasks_completed": 12,
                "tasks_failed": 0,
            },
        }
        assert worker.calls == 1
