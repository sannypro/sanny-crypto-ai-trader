from decimal import Decimal

import pytest

from sanny_crypto.analysis.engine import IndicatorParameters, TechnicalIndicatorEngine
from sanny_crypto.analysis.levels import find_support_resistance
from sanny_crypto.analysis.models import AnalysisCandle


def _candles(
    closes: list[str],
    *,
    interval: str = "1min",
    high_offset: str = "1",
    low_offset: str = "1",
) -> list[AnalysisCandle]:
    result = []
    for index, close_text in enumerate(closes):
        close = Decimal(close_text)
        low = close - Decimal(low_offset)
        if low <= 0:
            low = close / Decimal("2")
        result.append(
            AnalysisCandle(
                pair="btc_jpy",
                interval=interval,
                open=close,
                high=close + Decimal(high_offset),
                low=low,
                close=close,
                volume=Decimal("1"),
                timestamp=(index + 1) * 60_000,
            )
        )
    return result


def test_sma_ema_and_macd_seed_only_after_full_warmup():
    candles = _candles([str(value) for value in range(1, 51)])
    points = TechnicalIndicatorEngine().calculate(candles)

    assert points[18].sma_20 is None
    assert points[19].sma_20 == Decimal("10.5")
    assert points[7].ema_9 is None
    assert points[8].ema_9 == Decimal("5")
    assert points[48].ema_50 is None
    assert points[49].ema_50 == Decimal("25.5")
    assert points[24].macd_line is None
    assert points[32].macd_signal is None
    assert points[33].macd_signal is not None
    assert points[33].macd_histogram is not None


def test_rsi_handles_rising_falling_and_flat_markets():
    engine = TechnicalIndicatorEngine()
    rising = engine.calculate(_candles([str(value) for value in range(1, 20)]))
    falling = engine.calculate(_candles([str(value) for value in range(20, 1, -1)]))
    flat = engine.calculate(_candles(["10"] * 20))

    assert rising[-1].rsi_14 == Decimal("100")
    assert falling[-1].rsi_14 == Decimal("0")
    assert flat[-1].rsi_14 == Decimal("50")


def test_bollinger_bands_are_symmetric_around_sma():
    points = TechnicalIndicatorEngine().calculate(
        _candles([str(value) for value in range(1, 31)])
    )
    latest = points[-1]
    assert latest.bollinger_middle is not None
    assert latest.bollinger_upper is not None
    assert latest.bollinger_lower is not None
    assert latest.bollinger_upper - latest.bollinger_middle == (
        latest.bollinger_middle - latest.bollinger_lower
    )


def test_atr_and_rolling_vwap_are_calculated_after_warmup():
    candles = _candles([str(value) for value in range(100, 125)])
    points = TechnicalIndicatorEngine().calculate(candles)
    assert points[12].atr_14 is None
    assert points[13].atr_14 == Decimal("2")
    assert points[18].rolling_vwap_20 is None
    assert points[19].rolling_vwap_20 is not None


def test_zero_volume_window_has_no_vwap():
    candles = [
        candle.model_copy(update={"volume": Decimal("0")})
        for candle in _candles([str(value) for value in range(1, 25)])
    ]
    points = TechnicalIndicatorEngine().calculate(candles)
    assert points[-1].rolling_vwap_20 is None


def test_engine_rejects_out_of_order_or_inconsistent_candles():
    engine = TechnicalIndicatorEngine()
    candles = _candles(["100", "101", "102"])
    with pytest.raises(ValueError, match="strictly increasing"):
        engine.calculate([candles[1], candles[0], candles[2]])

    invalid = candles[0].model_copy(update={"high": Decimal("1")})
    with pytest.raises(ValueError, match="high is inconsistent"):
        engine.calculate([invalid])


def test_indicator_parameters_validate_period_relationships():
    with pytest.raises(ValueError, match="fast EMA"):
        IndicatorParameters(ema_fast_period=30, ema_slow_period=20)
    with pytest.raises(ValueError, match="positive"):
        IndicatorParameters(rsi_period=0)


def test_support_and_resistance_levels_find_confirmed_pivots():
    lows = [10, 9, 8, 9, 10, 11, 10, 9, 10, 11, 12]
    highs = [12, 11, 10, 11, 12, 13, 12, 11, 12, 13, 14]
    candles = []
    for index, (low, high) in enumerate(zip(lows, highs)):
        close = Decimal("12")
        candles.append(
            AnalysisCandle(
                pair="btc_jpy",
                interval="1min",
                open=close,
                high=Decimal(high),
                low=Decimal(low),
                close=close,
                volume=Decimal("1"),
                timestamp=(index + 1) * 60_000,
            )
        )

    supports, resistances = find_support_resistance(
        candles,
        left_bars=1,
        right_bars=1,
        lookback=11,
        tolerance_bps=Decimal("1500"),
    )
    assert supports
    assert resistances
    assert supports[0].kind == "support"
    assert supports[0].price < Decimal("12")
    assert resistances[0].kind == "resistance"
    assert resistances[0].price > Decimal("12")


def test_short_history_returns_no_levels_instead_of_failing():
    candles = _candles(["100", "101", "102"])
    supports, resistances = find_support_resistance(candles)
    assert supports == []
    assert resistances == []
