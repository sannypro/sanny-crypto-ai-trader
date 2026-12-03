from decimal import Decimal

import pytest
from pydantic import ValidationError

from sanny_crypto.backtest.engine import BacktestEngine
from sanny_crypto.backtest.models import BacktestRequest, ReplayBar, ReplaySignal


def bars(rows):
    return [
        ReplayBar(
            timestamp_ms=timestamp, open=Decimal(str(open_)),
            high=Decimal(str(high)), low=Decimal(str(low)),
            close=Decimal(str(close)), volume=Decimal("1000"),
        )
        for timestamp, open_, high, low, close in rows
    ]


def signal(decision_at, close, **overrides):
    values = {
        "decision_at_ms": decision_at, "strategy": "trend_pullback",
        "research_candidate_approved": True, "signal_reference_close": str(close),
        "stop_distance_bps": "100", "target_distance_bps": "200",
    }
    values.update(overrides)
    return ReplaySignal.model_validate(values)


def request(data, signals, **overrides):
    values = {
        "pair": "btc_jpy", "bars": data, "signals": signals,
        "initial_capital_jpy": "100000", "fee_bps_per_side": "10",
        "slippage_bps_per_side": "2", "spread_bps_round_trip": "4",
        "max_holding_bars": 5, "run_stress_scenarios": False,
    }
    values.update(overrides)
    return BacktestRequest.model_validate(values)


def test_backtest_enters_next_bar_and_closes_at_take_profit_after_costs():
    data = bars([
        (0, 100, 101, 99, 100),
        (60_000, 100, 103, 99.9, 102),
        (120_000, 102, 105, 101, 104),
    ])
    result = BacktestEngine().run(request(data, [signal(60_000, 100)]))
    baseline = result.scenarios[0]
    assert baseline.metrics.total_trades == 1
    trade = baseline.trades[0]
    assert trade.entry_at_ms == 60_000
    assert trade.exit_reason == "take_profit"
    assert trade.entry_price > Decimal("100")
    assert trade.total_fees_jpy > 0
    assert result.order_submitted is False


def test_backtest_resolves_same_bar_stop_and_target_to_stop_first():
    data = bars([
        (0, 100, 101, 99, 100),
        (60_000, 100, 103, 98, 101),
    ])
    result = BacktestEngine().run(request(data, [signal(60_000, 100)]))
    assert result.scenarios[0].trades[0].exit_reason == "stop_loss"
    assert result.scenarios[0].trades[0].net_pnl_jpy < 0


def test_backtest_skips_unapproved_gap_and_overlapping_signals():
    data = bars([
        (0, 100, 101, 99, 100),
        (60_000, 100, 101, 99, 100),
        (120_000, 110, 112, 109, 111),
        (180_000, 110, 111, 109, 110),
    ])
    signals = [
        signal(60_000, 100),
        signal(120_000, 100, research_candidate_approved=False),
    ]
    result = BacktestEngine().run(request(data, signals))
    reasons = {item.reason for item in result.scenarios[0].skipped_signals}
    assert "entry_gap_exceeds_limit" in reasons
    assert "research_candidate_not_approved" in reasons


def test_backtest_emits_stress_cases_and_costs_reduce_performance():
    data = bars([
        (0, 100, 101, 99, 100),
        (60_000, 100, 103, 99.9, 102),
        (120_000, 102, 105, 101, 104),
    ])
    result = BacktestEngine().run(request(data, [signal(60_000, 100)], run_stress_scenarios=True))
    assert [scenario.scenario for scenario in result.scenarios] == [
        "baseline", "double_execution_costs", "stop_gap_100bps", "combined_stress"
    ]
    assert result.scenarios[1].metrics.total_fees_jpy >= result.scenarios[0].metrics.total_fees_jpy


def test_backtest_rejects_future_or_misaligned_signal_reference_data():
    data = bars([(0, 100, 101, 99, 100), (60_000, 100, 101, 99, 100)])
    with pytest.raises(ValidationError):
        request(data, [signal(60_000, 101)])
    with pytest.raises(ValidationError):
        request(data, [signal(90_000, 100)])


def test_backtest_rejects_invalid_ohlc_and_non_chronological_bars():
    with pytest.raises(ValidationError):
        ReplayBar(timestamp_ms=0, open=100, high=99, low=98, close=100, volume=1)
    data = bars([(60_000, 100, 101, 99, 100), (0, 100, 101, 99, 100)])
    with pytest.raises(ValidationError):
        request(data, [])
