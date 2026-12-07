from fastapi.testclient import TestClient

from sanny_crypto.selection.models import WalkForwardSelectionResponse
from sanny_crypto.main import app


class FakeCatalog:
    async def get_pairs(self):
        from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo
        return [BitbankPairInfo(
            name="btc_jpy", base_asset="btc", quote_asset="jpy",
            unit_amount="0.0001", is_enabled=True, stop_order=False,
            stop_order_and_cancel=False, stop_buy_order=False, stop_sell_order=False,
        )]

    async def get_statuses(self):
        from sanny_crypto.exchange.bitbank.catalog import BitbankPairStatus
        return [BitbankPairStatus(pair="btc_jpy", status="NORMAL", min_amount="0.0001")]


class FakeMarketClient:
    async def get_tickers(self, quote_currency=None):
        from decimal import Decimal
        from sanny_crypto.exchange.bitbank.models import Ticker
        import time
        return [Ticker(
            pair="btc_jpy", buy=Decimal("999"), sell=Decimal("1001"),
            high=Decimal("1100"), low=Decimal("900"), open=Decimal("950"),
            last=Decimal("1000"), vol=Decimal("100000"),
            timestamp=int(time.time() * 1000),
        )]


class FakeScanner:
    def scan(self, pairs, statuses, tickers, *, quote_currency, limit):
        from types import SimpleNamespace
        return SimpleNamespace(
            candidates=[SimpleNamespace(pair="btc_jpy", state="eligible")],
            eligible_count=1,
        )


class FakeSelectionService:
    async def select(self, pairs, **kwargs):
        return WalkForwardSelectionResponse(
            generated_at_ms=1_800_000_000_000,
            status="no_strategy_passed",
            total_scanner_eligible_pairs=1,
            pairs_evaluated=1,
            minimum_out_of_sample_folds=5,
            maximum_acceptable_drawdown_pct="5",
            candidates=[],
            no_trade_recommendation=True,
        )


def test_market_wide_selection_endpoint_returns_no_trade_when_no_strategy_passes():
    with TestClient(app) as client:
        client.app.state.bitbank_catalog_client = FakeCatalog()
        client.app.state.bitbank_public_client = FakeMarketClient()
        client.app.state.market_scanner_engine = FakeScanner()
        client.app.state.walk_forward_selection_service = FakeSelectionService()
        response = client.get("/api/v1/selection/market-wide?max_pairs=1")
    assert response.status_code == 200
    assert response.json()["status"] == "no_strategy_passed"
    assert response.json()["no_trade_recommendation"] is True
    assert response.json()["minimum_strategy_consistency_pct"] == "100"
    assert response.json()["pbo_computed"] is False
    assert response.json()["deflated_sharpe_ratio_computed"] is False


def test_market_wide_selection_restricts_pair_count():
    with TestClient(app) as client:
        response = client.get("/api/v1/selection/market-wide?max_pairs=20")
    assert response.status_code == 422



def test_market_wide_selection_rejects_short_validation_history():
    with TestClient(app) as client:
        too_short = client.get("/api/v1/selection/market-wide?candle_limit=9599")
        above_maximum = client.get("/api/v1/selection/market-wide?candle_limit=12001")
    assert too_short.status_code == 422
    assert above_maximum.status_code == 422



def test_data_readiness_endpoint_reports_insufficient_history_without_selecting():
    class EmptyHistory:
        async def load_frames(self, pair, *, limit):
            return {"1min": [], "5min": [], "15min": []}

    with TestClient(app) as client:
        client.app.state.backtest_service = EmptyHistory()
        response = client.get("/api/v1/selection/data-readiness/btc_jpy")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "insufficient_data"
    assert body["readiness_code"] == "PENDING_DATA"
    assert body["eligible_for_walk_forward"] is False
    assert body["observed_1m_candles"] == 0
    assert body["minimum_required_5m_candles"] == 1920
    assert body["minimum_required_15m_candles"] == 640


def test_data_readiness_endpoint_uses_compact_summary_without_loading_candle_rows():
    class SummaryOnlyHistory:
        async def get_readiness_summary(self, pair, *, now_ms, required_counts):
            assert pair == "btc_jpy"
            assert required_counts == {"1min": 9600, "5min": 1920, "15min": 640}
            return {
                interval: {
                    "candle_count": 0,
                    "first_ts": None,
                    "last_ts": None,
                    "invalid_or_unclosed_count": 0,
                    "invalid_ohlc_count": 0,
                    "gap_count": 0,
                    "non_monotonic_count": 0,
                }
                for interval in ("1min", "5min", "15min")
            }

        async def load_frames(self, *args, **kwargs):
            raise AssertionError("compact readiness should not export candle rows")

    with TestClient(app) as client:
        client.app.state.backtest_service = SummaryOnlyHistory()
        response = client.get("/api/v1/selection/data-readiness/btc_jpy")
    assert response.status_code == 200
    assert response.json()["status"] == "insufficient_data"
    assert response.json()["observed_1m_candles"] == 0
