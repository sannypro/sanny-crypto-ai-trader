from fastapi.testclient import TestClient

from sanny_crypto.main import app


def test_strategy_research_api_exists_and_returns_insufficient_data(monkeypatch):
    with TestClient(app) as client:
        async def empty_pair_catalog():
            return []

        monkeypatch.setattr(
            client.app.state.bitbank_catalog_client, "get_pairs", empty_pair_catalog
        )
        response = client.get("/api/v1/strategy/research/btc_jpy")
    assert response.status_code == 200
    data = response.json()
    assert data["pair"] == "btc_jpy"
    assert data["trade_execution_enabled"] is False
    assert data["news_guard"]["state"] == "unavailable"
    assert {item["strategy"] for item in data["candidates"]} == {
        "trend_pullback", "confirmed_breakout", "mean_reversion", "dip_buying",
    }


def test_strategy_research_api_validates_lookback():
    with TestClient(app) as client:
        response = client.get("/api/v1/strategy/research/btc_jpy?limit=10")
    assert response.status_code == 422


def test_strategy_research_api_rejects_invalid_pair_path():
    with TestClient(app) as client:
        response = client.get("/api/v1/strategy/research/../invalid")
    assert response.status_code in (404, 422)
