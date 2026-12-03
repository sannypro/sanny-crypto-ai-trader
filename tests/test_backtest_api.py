from decimal import Decimal

from fastapi.testclient import TestClient

from sanny_crypto.backtest.models import (
    BacktestMetrics,
    BacktestResponse,
    StressScenarioResult,
)
from sanny_crypto.main import app


class FakeBacktestService:
    async def run(self, pair, strategy, **kwargs):
        return BacktestResponse(
            pair=pair, strategy=strategy, generated_at_ms=1_800_000_000_000,
            first_candle_timestamp_ms=1_700_000_000_000,
            last_candle_timestamp_ms=1_700_100_000_000,
            candle_count_1m=100, candle_count_5m=80, candle_count_15m=70,
            fee_source="configured_assumption",
            metrics=BacktestMetrics(
                initial_capital_jpy=Decimal("100000"),
                ending_equity_jpy=Decimal("101000"), total_return_pct=Decimal("1"),
                buy_and_hold_return_pct=Decimal("2"), max_drawdown_pct=Decimal("1"),
                total_trades=1, winning_trades=1, losing_trades=0,
                win_rate_pct=Decimal("100"), expectancy_per_trade_jpy=Decimal("1000"),
                average_win_jpy=Decimal("1000"), average_loss_jpy=Decimal("0"),
                total_fees_jpy=Decimal("20"), estimated_execution_costs_jpy=Decimal("5"),
                exposure_time_pct=Decimal("10"), max_consecutive_losses=0,
                best_trade_jpy=Decimal("1000"), worst_trade_jpy=Decimal("1000"),
                daily_loss_limit_blocks=0, cooldown_blocks=0,
            ),
            stress_scenarios=[
                StressScenarioResult(
                    scenario=name, total_return_pct=Decimal("0.5"),
                    max_drawdown_pct=Decimal("1.5"), total_trades=1,
                    total_fees_jpy=Decimal("30"), estimated_execution_costs_jpy=Decimal("10"),
                    ending_equity_jpy=Decimal("100500"),
                )
                for name in ("fees_2x", "slippage_2x", "spread_3x", "flash_crash_stop_gap")
            ],
        )


def test_backtest_api_returns_metrics_and_stress_scenarios(monkeypatch):
    with TestClient(app) as client:
        client.app.state.backtest_service = FakeBacktestService()
        response = client.get("/api/v1/backtest/run/btc_jpy?strategy=trend_pullback")
    assert response.status_code == 200
    data = response.json()
    assert data["trade_execution_enabled"] is False
    assert data["metrics"]["total_trades"] == 1
    assert len(data["stress_scenarios"]) == 4
    assert data["historical_news_filter_applied"] is False


def test_backtest_api_rejects_invalid_pair_and_query_values():
    with TestClient(app) as client:
        invalid_pair = client.get("/api/v1/backtest/run/../invalid")
        invalid_capital = client.get("/api/v1/backtest/run/btc_jpy?initial_capital_jpy=0")
    assert invalid_pair.status_code in (404, 422)
    assert invalid_capital.status_code == 422


def test_backtest_api_reports_missing_historical_candles():
    class MissingHistoryService:
        async def run(self, pair, strategy, **kwargs):
            raise LookupError("Insufficient historical closed-candle data.")

    with TestClient(app) as client:
        client.app.state.backtest_service = MissingHistoryService()
        response = client.get("/api/v1/backtest/run/btc_jpy")
    assert response.status_code == 404
