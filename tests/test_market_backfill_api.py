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
