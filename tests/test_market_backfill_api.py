import asyncio
import hashlib
import hmac
import time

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


def make_signature(token: str, timestamp: str, body: bytes) -> str:
    message = timestamp.encode("ascii") + b"." + body
    return hmac.new(token.encode("utf-8"), message, hashlib.sha256).hexdigest()


def test_scheduled_backfill_cycle_uses_timestamped_hmac_without_sending_secret():
    with TestClient(app) as client:
        worker = FakeHistoricalBackfillWorker()
        client.app.state.market_data_backfill_worker = worker
        url = "/api/v1/market-data/backfill/cycle"
        body = b'{"source": "supabase-cron"}'

        client.app.state.settings = Settings()
        disabled = client.post(url, content=body)
        assert disabled.status_code == 503

        token = "c" * 64
        client.app.state.settings = Settings(backfill_admin_token=SecretStr(token))
        timestamp = str(int(time.time()))
        valid_signature = make_signature(token, timestamp, body)

        denied = client.post(
            url,
            content=body,
            headers={
                "X-Backfill-Timestamp": timestamp,
                "X-Backfill-Signature": "0" * 64,
            },
        )
        assert denied.status_code == 403
        assert worker.calls == 0

        expired_timestamp = str(int(time.time()) - 301)
        expired = client.post(
            url,
            content=body,
            headers={
                "X-Backfill-Timestamp": expired_timestamp,
                "X-Backfill-Signature": make_signature(
                    token, expired_timestamp, body
                ),
            },
        )
        assert expired.status_code == 403
        assert worker.calls == 0

        wrong_payload = b'{"source": "other"}'
        rejected_payload = client.post(
            url,
            content=wrong_payload,
            headers={
                "X-Backfill-Timestamp": timestamp,
                "X-Backfill-Signature": make_signature(
                    token, timestamp, wrong_payload
                ),
            },
        )
        assert rejected_payload.status_code == 403
        assert worker.calls == 0

        response = client.post(
            url,
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Backfill-Timestamp": timestamp,
                "X-Backfill-Signature": valid_signature,
            },
        )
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


class SlowHistoricalBackfillWorker:
    max_tasks_per_cycle = 12

    def __init__(self):
        self.calls = 0

    async def run_cycle(self):
        self.calls += 1
        await asyncio.sleep(0.2)
        return {
            "tasks_attempted": 12,
            "tasks_completed": 12,
            "tasks_failed": 0,
            "tasks_deferred": 0,
        }


def test_signed_backfill_webhook_acknowledges_immediately_and_deduplicates_active_cycle():
    with TestClient(app) as client:
        worker = SlowHistoricalBackfillWorker()
        client.app.state.market_data_backfill_worker = worker
        token = "d" * 64
        client.app.state.settings = Settings(backfill_admin_token=SecretStr(token))
        url = "/api/v1/market-data/backfill/cycle"
        body = b'{"source": "supabase-cron"}'
        timestamp = str(int(time.time()))
        headers = {
            "Content-Type": "application/json",
            "X-Backfill-Timestamp": timestamp,
            "X-Backfill-Signature": make_signature(token, timestamp, body),
        }

        first = client.post(url, content=body, headers=headers)
        assert first.status_code == 202
        assert first.json()["status"] == "accepted"
        assert first.json()["max_tasks_per_cycle"] == 12

        second = client.post(url, content=body, headers=headers)
        assert second.status_code == 202
        assert second.json()["status"] == "already_running"
        assert second.json()["run_id"] == first.json()["run_id"]

        time.sleep(0.3)
        assert worker.calls == 1
        status = client.app.state.market_data_backfill_cycle_status
        assert status["status"] == "completed"
        assert status["run_id"] == first.json()["run_id"]
        assert status["summary"]["tasks_completed"] == 12
