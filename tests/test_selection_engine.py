from decimal import Decimal

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.backtest.models import BacktestMetrics, BacktestResponse
from sanny_crypto.selection.engine import WalkForwardSelectionEngine


def make_frames(pair="btc_jpy", one_count=1200):
    frames = {}
    for interval, step, count in (
        ("1min", 60_000, one_count),
        ("5min", 300_000, (one_count + 4) // 5),
        ("15min", 900_000, (one_count + 14) // 15),
    ):
        rows = []
        for index in range(count):
            price = Decimal("100") + Decimal(index) / Decimal("100")
            rows.append(AnalysisCandle(
                pair=pair, interval=interval, timestamp=index * step,
                open=price, high=price + Decimal("1"), low=price - Decimal("1"),
                close=price + Decimal("0.2"), volume=Decimal("1000"),
                is_closed=True,
            ))
        frames[interval] = rows
    return frames


def backtest_response(pair, strategy, *, start, return_pct, drawdown, trades, profit_factor):
    return BacktestResponse(
        pair=pair, strategy=strategy,
        generated_at_ms=1_800_000_000_000,
        first_candle_timestamp_ms=0,
        last_candle_timestamp_ms=1_800_000,
        candle_count_1m=1200, candle_count_5m=240, candle_count_15m=80,
        fee_source="configured_assumption",
        metrics=BacktestMetrics(
            initial_capital_jpy=Decimal("100000"),
            ending_equity_jpy=Decimal("100000") * (Decimal("1") + return_pct / Decimal("100")),
            total_return_pct=return_pct, buy_and_hold_return_pct=Decimal("1"),
            max_drawdown_pct=drawdown, total_trades=trades,
            winning_trades=trades, losing_trades=0, win_rate_pct=Decimal("100"),
            profit_factor=profit_factor,
            expectancy_per_trade_jpy=Decimal("100"),
            average_win_jpy=Decimal("100"), average_loss_jpy=Decimal("0"),
            total_fees_jpy=Decimal("20"), estimated_execution_costs_jpy=Decimal("5"),
            exposure_time_pct=Decimal("10"), max_consecutive_losses=0,
            best_trade_jpy=Decimal("200"), worst_trade_jpy=Decimal("20"),
            daily_loss_limit_blocks=0, cooldown_blocks=0,
        ),
        stress_scenarios=[],
    )


class FakeBacktestEngine:
    def __init__(self, *, oos_return=Decimal("3"), stable=True):
        self.oos_return = oos_return
        self.stable = stable

    def run(self, pair, strategy, frames, **kwargs):
        oos = kwargs.get("trade_start_timestamp_ms") is not None
        if oos:
            result = self.oos_return
            return backtest_response(
                pair, strategy, start=True, return_pct=result,
                drawdown=Decimal("1"), trades=4, profit_factor=None,
            )
        train_return = Decimal("5") if strategy == "trend_pullback" else Decimal("2")
        return backtest_response(
            pair, strategy, start=False, return_pct=train_return,
            drawdown=Decimal("1"), trades=5, profit_factor=Decimal("1.5"),
        )


def test_walk_forward_requires_same_strategy_and_positive_oos_across_two_folds():
    selector = WalkForwardSelectionEngine(backtest_engine=FakeBacktestEngine())
    result = selector.evaluate_pair("btc_jpy", make_frames())
    assert result.state == "passed"
    assert result.selected_strategy == "trend_pullback"
    assert result.folds_evaluated == 2
    assert result.folds_passed == 2
    assert result.compounded_out_of_sample_return_pct > 0


def test_walk_forward_recommends_no_trade_when_oos_returns_are_negative():
    selector = WalkForwardSelectionEngine(
        backtest_engine=FakeBacktestEngine(oos_return=Decimal("-1"))
    )
    result = selector.evaluate_pair("btc_jpy", make_frames())
    assert result.state == "rejected"
    assert result.selected_strategy is None
    assert "one_or_more_out_of_sample_folds_failed" in result.reasons


def test_walk_forward_returns_insufficient_data_for_short_history():
    selector = WalkForwardSelectionEngine(backtest_engine=FakeBacktestEngine())
    result = selector.evaluate_pair("btc_jpy", make_frames(one_count=600))
    assert result.state == "insufficient_data"
    assert "insufficient_1m_history_for_two_walk_forward_folds" in result.reasons


def test_market_selector_never_names_winner_without_a_passing_candidate():
    selector = WalkForwardSelectionEngine(backtest_engine=FakeBacktestEngine())
    failed = selector.evaluate_pair(
        "btc_jpy", make_frames(),
    ).model_copy(update={"state": "rejected", "selected_strategy": None})
    result = selector.select_market(
        [failed], generated_at_ms=1_800_000_000_000,
        total_scanner_eligible_pairs=5,
    )
    assert result.status == "no_strategy_passed"
    assert result.selected_pair is None
    assert result.no_trade_recommendation is True
