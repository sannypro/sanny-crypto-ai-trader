from fastapi.testclient import TestClient

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus
from sanny_crypto.main import app


class FakeCatalog:
    async def get_pairs(self):
        return [BitbankPairInfo(
            name="btc_jpy", base_asset="btc", quote_asset="jpy",
            taker_fee_rate_quote="0.0012", unit_amount="0.0001",
            is_enabled=True, stop_order=False, stop_order_and_cancel=False,
            stop_buy_order=False, stop_sell_order=False,
        )]

    async def get_statuses(self):
        return [BitbankPairStatus(pair="btc_jpy", status="NORMAL", min_amount="0.0001")]


def test_risk_controls_endpoint_reports_paper_mode():
    with TestClient(app) as client:
        response = client.get("/api/v1/risk/controls")
    assert response.status_code == 200
    assert response.json()["trading_mode"] == "paper"
    assert response.json()["live_trading_enabled"] is False


def test_risk_evaluation_endpoint_returns_sized_paper_decision():
    with TestClient(app) as client:
        client.app.state.bitbank_catalog_client = FakeCatalog()
        response = client.post("/api/v1/risk/evaluate", json={
            "pair": "btc_jpy", "entry_price": "10000000", "stop_price": "9900000",
            "target_price": "10200000", "strategy_candidate_approved": True,
            "market_data_fresh": True, "news_guard_clear": True,
            "order_book_state": "ready", "estimated_slippage_bps_per_side": "5",
            "spread_cost_buffer_bps": "10",
            "portfolio": {
                "equity_jpy": "200000", "available_cash_jpy": "200000",
                "current_open_exposure_jpy": "0", "active_positions_count": 0,
                "day_start_equity_jpy": "200000", "daily_pnl_jpy": "0",
                "trades_today": 0, "consecutive_losses": 0,
                "open_position_pairs": [],
            },
        })
    assert response.status_code == 200
    assert response.json()["state"] == "approved"
    assert response.json()["side"] == "long_spot_only"
    assert float(response.json()["approved_quantity"]) > 0


def test_risk_evaluation_rejects_invalid_pair_path():
    with TestClient(app) as client:
        response = client.post("/api/v1/risk/evaluate", json={
            "pair": "../btc_jpy", "entry_price": "100", "stop_price": "99",
            "portfolio": {
                "equity_jpy": "100000", "available_cash_jpy": "100000",
                "current_open_exposure_jpy": "0", "day_start_equity_jpy": "100000",
                "daily_pnl_jpy": "0",
            },
        })
    assert response.status_code == 422
