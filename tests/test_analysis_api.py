from fastapi.testclient import TestClient

from sanny_crypto.main import app


def test_indicator_api_returns_clear_not_found_for_missing_history():
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/analysis/indicators/pair_without_data?interval=1min&limit=200"
        )
    assert response.status_code == 404
    assert "No stored" in response.json()["detail"]


def test_indicator_api_validates_lookback():
    with TestClient(app) as client:
        response = client.get(
            "/api/v1/analysis/indicators/btc_jpy?interval=1min&limit=10"
        )
    assert response.status_code == 422
