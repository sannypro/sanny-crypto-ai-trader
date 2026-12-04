from decimal import Decimal

import pytest

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.backtest.engine import ShortTermBacktestEngine, _Scenario, _Setup


def candle(pair, interval, timestamp, open_price, high, low, close, volume="1000"):
    return AnalysisCandle(
        pair=pair, interval=interval, timestamp=timestamp,
        open=Decimal(str(open_price)), high=Decimal(str(high)),
        low=Decimal(str(low)), close=Decimal(str(close)),
        volume=Decimal(str(volume)), is_closed=True,
    )


def frames(pair="btc_jpy"):
    result = {}
    for interval, step in (("1min", 60_000), ("5min", 300_000), ("15min", 900_000)):
        result[interval] = [
            candle(pair, interval, index * step, 100 + index, 102 + index, 99 + index, 101 + index)
            for index in range(70)
        ]
    return result


def test_backtest_simulator_enters_on_next_bar_open_and_stop_wins_when_both_hit():
    engine = ShortTermBacktestEngine()
    one = [
        candle("btc_jpy", "1min", 0, 100, 101, 99, 100),
        candle("btc_jpy", "1min", 60_000, 100, 115, 90, 105),
        candle("btc_jpy", "1min", 120_000, 105, 106, 104, 105),
    ]
    setups = {0: _Setup(0, Decimal("95"), Decimal("110"))}
    metrics, trades = engine._simulate(
        one, setups, initial_capital=Decimal("100000"),
        fee_bps=Decimal("0"), slippage_bps=Decimal("0"),
        spread_bps=Decimal("0"), quantity_step=Decimal("0.0001"),
        max_holding_bars=10, scenario=_Scenario("test"),
    )
    assert len(trades) == 1
    assert trades[0].entry_timestamp_ms == 60_000
    assert trades[0].entry_reference_price == Decimal("100")
    assert trades[0].exit_reason == "stop_loss"
    assert trades[0].exit_reference_price == Decimal("95")
    assert metrics.total_trades == 1


def test_backtest_simulator_applies_fee_and_slippage_costs():
    engine = ShortTermBacktestEngine()
    one = [
        candle("btc_jpy", "1min", 0, 100, 101, 99, 100),
        candle("btc_jpy", "1min", 60_000, 100, 106, 99, 105),
        candle("btc_jpy", "1min", 120_000, 105, 106, 104, 105),
    ]
    setups = {0: _Setup(0, Decimal("95"), Decimal("104"))}
    metrics, trades = engine._simulate(
        one, setups, initial_capital=Decimal("100000"),
        fee_bps=Decimal("10"), slippage_bps=Decimal("5"),
        spread_bps=Decimal("10"), quantity_step=Decimal("0.0001"),
        max_holding_bars=10, scenario=_Scenario("test"),
    )
    assert trades[0].total_costs_jpy > 0
    assert metrics.total_fees_jpy > 0
    assert metrics.estimated_execution_costs_jpy > 0


def test_backtest_requires_closed_candles_and_sufficient_timeframes():
    engine = ShortTermBacktestEngine()
    data = frames()
    data["5min"][-1] = data["5min"][-1].model_copy(update={"is_closed": False})
    with pytest.raises(ValueError, match="closed"):
        engine.run("btc_jpy", "trend_pullback", data)



def test_walk_forward_oos_cutoff_excludes_signals_from_training_window():
    engine = ShortTermBacktestEngine()
    one = [
        candle("btc_jpy", "1min", 0, 100, 101, 99, 100),
        candle("btc_jpy", "1min", 60_000, 100, 106, 99, 105),
        candle("btc_jpy", "1min", 120_000, 105, 106, 104, 105),
    ]
    setups = {0: _Setup(0, Decimal("95"), Decimal("110"))}
    metrics, trades = engine._simulate(
        one, setups, initial_capital=Decimal("100000"),
        fee_bps=Decimal("0"), slippage_bps=Decimal("0"),
        spread_bps=Decimal("0"), quantity_step=Decimal("0.0001"),
        max_holding_bars=10, scenario=_Scenario("oos"), trade_start_timestamp_ms=120_000,
    )
    assert trades == []
    assert metrics.total_trades == 0


def test_consecutive_loss_limit_does_not_reset_at_midnight_japan_time():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    engine = ShortTermBacktestEngine(maximum_consecutive_losses=1, loss_cooldown_seconds=0)
    first = int(datetime(2026, 12, 3, 23, 57, tzinfo=ZoneInfo("Asia/Tokyo")).timestamp() * 1000)
    one = [
        candle("btc_jpy", "1min", first, 100, 101, 99, 100),
        candle("btc_jpy", "1min", first + 60_000, 100, 101, 90, 96),
        candle("btc_jpy", "1min", first + 120_000, 100, 101, 99, 100),
        candle("btc_jpy", "1min", first + 180_000, 100, 101, 99, 100),
    ]
    setups = {
        0: _Setup(0, Decimal("95"), Decimal("110")),
        1: _Setup(1, Decimal("95"), Decimal("110")),
    }
    _, trades = engine._simulate(
        one, setups, initial_capital=Decimal("100000"),
        fee_bps=Decimal("0"), slippage_bps=Decimal("0"),
        spread_bps=Decimal("0"), quantity_step=Decimal("0.0001"),
        max_holding_bars=10, scenario=_Scenario("test"),
    )
    assert len(trades) == 1
    assert trades[0].exit_reason == "stop_loss"


def test_dip_buying_can_generate_a_setup_in_a_bearish_regime():
    from types import SimpleNamespace

    from sanny_crypto.analysis.models import IndicatorPoint

    engine = ShortTermBacktestEngine()
    pair = "btc_jpy"
    end_ms = 100_000_000_000 + 899 * 60_000
    one = []
    for index in range(900):
        timestamp = 100_000_000_000 + index * 60_000
        close = Decimal("102") if index == 898 else Decimal("100")
        open_price = Decimal("101") if index == 898 else Decimal("100")
        low = Decimal("99") if index == 898 else Decimal("99.5")
        high = Decimal("103") if index == 898 else Decimal("101")
        one.append(candle(pair, "1min", timestamp, open_price, high, low, close))
    five = [
        candle(pair, "5min", end_ms - 180 * 300_000 + i * 300_000, 100, 101, 99, 100)
        for i in range(180)
    ]
    fifteen = [
        candle(pair, "15min", end_ms - 180 * 900_000 + i * 900_000, 100, 101, 99, 100)
        for i in range(180)
    ]

    def point(index):
        rsi = Decimal("35") if index == 898 else Decimal("28")
        return IndicatorPoint(
            timestamp=one[index].timestamp,
            close=one[index].close,
            ema_9=Decimal("100"),
            ema_21=Decimal("100"),
            rsi_14=rsi,
            bollinger_lower=Decimal("100"),
            atr_14=Decimal("1"),
        )

    engine.indicators.calculate = lambda rows: [point(i) for i in range(len(rows))]

    def intelligence(rows):
        interval = rows[-1].interval
        return SimpleNamespace(
            market_regime="bearish" if interval in {"5min", "15min"} else "transitional",
            volatility_regime="normal",
            volume_ratio=Decimal("1.2"),
            breakout=SimpleNamespace(status="none"),
        )

    engine.intelligence.analyze = intelligence
    setups = engine._signal_setups(
        "dip_buying", {"1min": one, "5min": five, "15min": fifteen}
    )
    assert 898 in setups


def test_mean_reversion_requires_a_sideways_regime_and_reversal_confirmation():
    from types import SimpleNamespace

    from sanny_crypto.analysis.models import IndicatorPoint

    engine = ShortTermBacktestEngine()
    pair = "btc_jpy"
    end_ms = 100_000_000_000 + 899 * 60_000
    one = []
    for index in range(900):
        timestamp = 100_000_000_000 + index * 60_000
        close = Decimal("102") if index == 898 else Decimal("100")
        open_price = Decimal("101") if index == 898 else Decimal("100")
        low = Decimal("99") if index == 898 else Decimal("99.5")
        high = Decimal("103") if index == 898 else Decimal("101")
        one.append(candle(pair, "1min", timestamp, open_price, high, low, close))
    five = [
        candle(pair, "5min", end_ms - 180 * 300_000 + i * 300_000, 100, 101, 99, 100)
        for i in range(180)
    ]
    fifteen = [
        candle(pair, "15min", end_ms - 180 * 900_000 + i * 900_000, 100, 101, 99, 100)
        for i in range(180)
    ]

    def point(index):
        rsi = Decimal("42") if index == 898 else Decimal("38")
        return IndicatorPoint(
            timestamp=one[index].timestamp,
            close=one[index].close,
            rsi_14=rsi,
            bollinger_lower=Decimal("100"),
            atr_14=Decimal("1"),
        )

    engine.indicators.calculate = lambda rows: [point(i) for i in range(len(rows))]

    def intelligence(rows):
        interval = rows[-1].interval
        regime = "sideways" if interval == "5min" else (
            "transitional" if interval == "15min" else "sideways"
        )
        return SimpleNamespace(
            market_regime=regime,
            volatility_regime="normal",
            volume_ratio=Decimal("1.0"),
            breakout=SimpleNamespace(status="none"),
        )

    engine.intelligence.analyze = intelligence
    setups = engine._signal_setups(
        "mean_reversion", {"1min": one, "5min": five, "15min": fifteen}
    )
    assert 898 in setups
