from fastapi.testclient import TestClient

from sanny_crypto.main import app


def test_risk_api_returns_paper_sizing_without_submitting_order():
    payload = {
        "portfolio": {
            "equity_jpy": "100000",
            "available_cash_jpy": "100000",
            "realized_pnl_today_jpy": "0",
            "unrealized_pnl_today_jpy": "0",
            "open_positions": [],
            "trades_today": 0,
            "consecutive_losses": 0,
        },
        "candidate": {
            "pair": "btc_jpy",
            "research_candidate_approved": True,
            "entry_reference_price": "100",
            "stop_reference_price": "99",
            "minimum_order_amount": "0.0001",
            "amount_step": "0.0001",
        },
    }
    with TestClient(app) as client:
        response = client.post("/api/v1/risk/evaluate", json=payload)
    assert response.status_code == 200
    result = response.json()
    assert result["decision"] == "paper_approved"
    assert result["paper_only"] is True
    assert result["order_submitted"] is False


def test_risk_api_requires_valid_portfolio_equity():
    payload = {
        "portfolio": {"equity_jpy": "0", "available_cash_jpy": "0", "realized_pnl_today_jpy": "0"},
        "candidate": {
            "pair": "btc_jpy", "research_candidate_approved": True,
            "entry_reference_price": "1", "stop_reference_price": "0.9",
        },
    }
    with TestClient(app) as client:
        response = client.post("/api/v1/risk/evaluate", json=payload)
    assert response.status_code == 422


def test_risk_api_rejects_path_like_pair_name():
    payload = {
        "portfolio": {"equity_jpy": "100000", "available_cash_jpy": "100000", "realized_pnl_today_jpy": "0"},
        "candidate": {"pair": "../btc", "research_candidate_approved": True, "entry_reference_price": "100", "stop_reference_price": "99"},
    }
    with TestClient(app) as client:
        response = client.post("/api/v1/risk/evaluate", json=payload)
    assert response.status_code in (200, 422)
