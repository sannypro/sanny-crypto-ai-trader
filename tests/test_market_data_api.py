import asyncio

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



def test_market_wide_readiness_reports_scanner_and_candle_blockers():
    from decimal import Decimal

    from sanny_crypto.scanner.models import (
        MarketCandidate,
        MarketScannerResponse,
        ScannerFilters,
    )

    class FakeCatalog:
        async def get_pairs(self):
            return []

        async def get_statuses(self):
            return []

    class FakeMarketClient:
        async def get_tickers(self, quote_currency=None):
            return []

    class FakeScanner:
        def scan(self, pairs, statuses, tickers, *, quote_currency, limit, now_ms):
            candidates = [
                MarketCandidate(
                    pair="btc_jpy", base_asset="BTC", quote_asset="JPY",
                    enabled=True, minimum_order_amount=Decimal("0.0001"),
                    state="eligible", rank=1,
                ),
                MarketCandidate(
                    pair="eth_jpy", base_asset="ETH", quote_asset="JPY",
                    enabled=True, minimum_order_amount=Decimal("0.001"),
                    state="eligible", rank=2,
                ),
                MarketCandidate(
                    pair="small_jpy", base_asset="SMALL", quote_asset="JPY",
                    enabled=True, minimum_order_amount=Decimal("1"),
                    state="rejected", rejection_reasons=["turnover_below_minimum"],
                ),
            ]
            return MarketScannerResponse(
                generated_at_ms=now_ms, quote_currency="JPY",
                universe_count=3, ticker_count=2, eligible_count=2,
                rejected_count=1,
                filters=ScannerFilters(
                    quote_currency="JPY",
                    minimum_turnover_24h_jpy=Decimal("5000000"),
                    maximum_spread_bps=Decimal("30"),
                    maximum_ticker_age_seconds=90,
                ),
                candidates=candidates[:limit],
            )

    class FakeBacktestService:
        def __init__(self):
            self.active_reads = 0
            self.max_active_reads = 0

        async def load_frames(self, pair, *, limit, now_ms):
            self.active_reads += 1
            self.max_active_reads = max(self.max_active_reads, self.active_reads)
            try:
                await asyncio.sleep(0.01)
                return {"1min": [], "5min": [], "15min": []}
            finally:
                self.active_reads -= 1

    with TestClient(app) as client:
        client.app.state.bitbank_catalog_client = FakeCatalog()
        client.app.state.bitbank_public_client = FakeMarketClient()
        client.app.state.market_scanner_engine = FakeScanner()
        backtest_service = FakeBacktestService()
        client.app.state.backtest_service = backtest_service
        assert client.app.state.settings.market_data_api_readiness_concurrency == 1
        response = client.get("/api/v1/market-data/readiness/market-wide")

    assert response.status_code == 200
    body = response.json()
    assert body["universe_count"] == 3
    assert body["scanner_eligible_count"] == 2
    assert body["scanner_rejected_count"] == 1
    assert body["data_ready_count"] == 0
    assert body["candidates"][0]["data_readiness"]["status"] == "insufficient_data"
    assert body["candidates"][0]["data_readiness"]["readiness_code"] == "PENDING_DATA"
    assert body["candidates"][2]["scanner_candidate"]["rejection_reasons"] == [
        "turnover_below_minimum"
    ]
    assert backtest_service.max_active_reads == 1
