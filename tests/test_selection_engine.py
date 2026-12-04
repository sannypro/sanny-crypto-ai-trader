from decimal import Decimal

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.backtest.models import (
    BacktestMetrics, BacktestResponse, StressScenarioResult,
)
from sanny_crypto.selection.engine import WalkForwardSelectionEngine


def make_frames(pair="btc_jpy", one_count=9600):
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


def backtest_response(pair, strategy, *, return_pct, drawdown, trades, profit_factor, stress=True):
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
            expectancy_per_trade_jpy=Decimal("100"), average_win_jpy=Decimal("100"),
            average_loss_jpy=Decimal("0"), total_fees_jpy=Decimal("20"),
            estimated_execution_costs_jpy=Decimal("5"), exposure_time_pct=Decimal("10"),
            max_consecutive_losses=0, best_trade_jpy=Decimal("200"),
            worst_trade_jpy=Decimal("20"), daily_loss_limit_blocks=0, cooldown_blocks=0,
        ),
        stress_scenarios=[
            StressScenarioResult(
                scenario="flash_crash_stop_gap", total_return_pct=Decimal("0.1"),
                max_drawdown_pct=Decimal("2"), total_trades=trades,
                total_fees_jpy=Decimal("40"), estimated_execution_costs_jpy=Decimal("25"),
                ending_equity_jpy=Decimal("100100"),
            )
        ] if stress else [],
    )


class FakeBacktestEngine:
    def __init__(
        self, *, oos_return=Decimal("3"), oos_profit_factor=Decimal("1.5"),
        unstable=False, stress=True,
    ):
        self.oos_return = oos_return
        self.oos_profit_factor = oos_profit_factor
        self.unstable = unstable
        self.stress = stress

    def run(self, pair, strategy, frames, **kwargs):
        is_oos = kwargs.get("trade_start_timestamp_ms") is not None
        if is_oos:
            return backtest_response(
                pair, strategy, return_pct=self.oos_return,
                drawdown=Decimal("1"), trades=5,
                profit_factor=self.oos_profit_factor, stress=self.stress,
            )
        if self.unstable and (len(frames["1min"]) // 720) % 2:
            train_return = Decimal("1") if strategy == "confirmed_breakout" else Decimal("0.2")
        else:
            if strategy == "trend_pullback":
                train_return = Decimal("5")
            elif strategy == "confirmed_breakout":
                train_return = Decimal("2")
            else:
                train_return = Decimal("-0.5")
        return backtest_response(
            pair, strategy, return_pct=train_return,
            drawdown=Decimal("1"), trades=15, profit_factor=Decimal("1.5"),
            stress=False,
        )


def selector(fake=None):
    return WalkForwardSelectionEngine(
        backtest_engine=fake or FakeBacktestEngine(),
        minimum_train_trades=12, minimum_out_of_sample_trades=5,
        minimum_out_of_sample_folds=5, minimum_positive_out_of_sample_folds=4,
        minimum_total_out_of_sample_trades=25,
        maximum_acceptable_drawdown_pct=Decimal("3"),
        maximum_training_drawdown_pct=Decimal("6"),
        minimum_training_profit_factor=Decimal("1.05"),
        minimum_out_of_sample_profit_factor=Decimal("1.05"),
        minimum_strategy_consistency_pct=Decimal("100"),
        maximum_stress_drawdown_pct=Decimal("6"),
        minimum_stress_return_pct=Decimal("-2.5"),
    )


def test_walk_forward_selects_only_after_five_positive_stress_checked_oos_folds():
    result = selector().evaluate_pair("btc_jpy", make_frames())
    assert result.state == "passed"
    assert result.selected_strategy == "trend_pullback"
    assert result.folds_evaluated == 5
    assert result.folds_passed == 5
    assert result.positive_out_of_sample_folds == 5
    assert result.strategy_consistency_pct == Decimal("100")
    assert result.strategy_trials == 20
    assert result.compounded_out_of_sample_return_pct > 0
    assert result.worst_stress_drawdown_pct == Decimal("2")


def test_walk_forward_recommends_no_trade_when_oos_returns_are_negative():
    result = selector(FakeBacktestEngine(oos_return=Decimal("-1"))).evaluate_pair(
        "btc_jpy", make_frames()
    )
    assert result.state == "rejected"
    assert result.selected_strategy is None
    assert "too_few_out_of_sample_folds_passed" in result.reasons


def test_walk_forward_rejects_undefined_out_of_sample_profit_factor():
    result = selector(
        FakeBacktestEngine(oos_profit_factor=None)
    ).evaluate_pair("btc_jpy", make_frames())
    assert result.state == "rejected"
    assert "out_of_sample_profit_factor_below_hurdle" in result.folds[0].reasons


def test_walk_forward_rejects_missing_stress_results():
    result = selector(FakeBacktestEngine(stress=False)).evaluate_pair(
        "btc_jpy", make_frames()
    )
    assert result.state == "rejected"
    assert "worst_stress_drawdown_above_limit" in result.reasons


def test_walk_forward_rejects_unstable_training_strategy_selection():
    result = selector(FakeBacktestEngine(unstable=True)).evaluate_pair(
        "btc_jpy", make_frames(one_count=9600)
    )
    assert result.state == "rejected"
    assert "training_strategy_selection_not_stable" in result.reasons


def test_walk_forward_returns_insufficient_data_for_short_history():
    result = selector().evaluate_pair("btc_jpy", make_frames(one_count=9500))
    assert result.state == "insufficient_data"
    assert "requires_at_least_9600_closed_1m_candles" in result.reasons


def test_market_selector_never_names_winner_without_a_passing_candidate():
    failed = selector().evaluate_pair(
        "btc_jpy", make_frames(),
    ).model_copy(update={"state": "rejected", "selected_strategy": None})
    result = selector().select_market(
        [failed], generated_at_ms=1_800_000_000_000,
        total_scanner_eligible_pairs=5,
    )
    assert result.status == "no_strategy_passed"
    assert result.selected_pair is None
    assert result.no_trade_recommendation is True


def test_market_selector_uses_scanner_rank_not_best_oos_return():
    selector_engine = selector()
    lower_rank = selector_engine.evaluate_pair("eth_jpy", make_frames()).model_copy(
        update={"scanner_rank": 2, "selection_score": Decimal("99")}
    )
    higher_rank = selector_engine.evaluate_pair("btc_jpy", make_frames()).model_copy(
        update={"scanner_rank": 1, "selection_score": Decimal("1")}
    )
    result = selector_engine.select_market(
        [lower_rank, higher_rank], generated_at_ms=1_800_000_000_000,
        total_scanner_eligible_pairs=2,
    )
    assert result.selected_pair == "btc_jpy"
    assert result.candidates[0].pair == "btc_jpy"
