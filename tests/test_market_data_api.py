from fastapi.testclient import TestClient

from sanny_crypto.main import app


def test_market_data_status_and_event_list_routes():
    with TestClient(app) as client:
        status = client.get("/api/v1/market-data/status")
        assert status.status_code == 200
        assert status.json()["exchange"] == "bitbank"
        assert status.json()["stream_enabled"] is False

        events = client.get("/api/v1/market-data/events?limit=10&pair=not_a_real_pair")
        assert events.status_code == 200
        assert events.json() == []
