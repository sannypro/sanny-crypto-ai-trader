from fastapi.testclient import TestClient

from sanny_crypto.main import app


def test_backtest_api_returns_read_only_baseline_and_stress_results():
    payload = {
        "pair": "btc_jpy",
        "bars": [
            {"timestamp_ms": 0, "open": "100", "high": "101", "low": "99", "close": "100", "volume": "1000"},
            {"timestamp_ms": 60000, "open": "100", "high": "103", "low": "99.9", "close": "102", "volume": "1000"},
            {"timestamp_ms": 120000, "open": "102", "high": "105", "low": "101", "close": "104", "volume": "1000"},
        ],
        "signals": [{
            "decision_at_ms": 60000, "strategy": "trend_pullback",
            "research_candidate_approved": True, "signal_reference_close": "100",
            "stop_distance_bps": "100", "target_distance_bps": "200",
        }],
    }
    with TestClient(app) as client:
        response = client.post("/api/v1/backtest/simulate", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["execution_enabled"] is False
    assert data["order_submitted"] is False
    assert len(data["scenarios"]) == 4
    assert data["scenarios"][0]["metrics"]["total_trades"] == 1


def test_backtest_api_rejects_invalid_pair_and_bars():
    with TestClient(app) as client:
        response = client.post("/api/v1/backtest/simulate", json={
            "pair": "../invalid", "bars": [], "signals": [],
        })
    assert response.status_code == 422
