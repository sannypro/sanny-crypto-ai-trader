from decimal import Decimal

import pytest

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.intelligence.engine import (
    MarketIntelligenceEngine,
    MarketIntelligenceParameters,
)


def _candles(
    count: int = 120,
    *,
    trend: str = "up",
    last_volume: str | None = None,
    last_closed: bool | None = True,
) -> list[AnalysisCandle]:
    result = []
    for index in range(count):
        if trend == "up":
            close = Decimal("100") + Decimal(index) * Decimal("0.8")
        elif trend == "down":
            close = Decimal("200") - Decimal(index) * Decimal("0.8")
        else:
            close = Decimal("100") + (Decimal("1") if index % 2 else Decimal("-1"))
        high = close + Decimal("0.35")
        low = close - Decimal("0.35")
        volume = Decimal(last_volume) if index == count - 1 and last_volume else Decimal("10")
        result.append(
            AnalysisCandle(
                pair="btc_jpy",
                interval="1min",
                open=close - Decimal("0.1"),
                high=high,
                low=low,
                close=close,
                volume=volume,
                timestamp=(index + 1) * 60_000,
                is_closed=last_closed if index == count - 1 else True,
            )
        )
    return result


def test_strong_rising_series_is_classified_as_bullish():
    result = MarketIntelligenceEngine().analyze(_candles())
    assert result.market_regime == "bullish"
    assert result.adx_14 is not None and result.adx_14 >= Decimal("25")
    assert result.plus_di_14 > result.minus_di_14
    assert result.momentum_score is not None and result.momentum_score > 0


def test_strong_falling_series_is_classified_as_bearish():
    result = MarketIntelligenceEngine().analyze(_candles(trend="down"))
    assert result.market_regime == "bearish"
    assert result.minus_di_14 > result.plus_di_14
    assert result.momentum_score is not None and result.momentum_score < 0


def test_flat_market_is_not_mislabelled_as_directional_trend():
    result = MarketIntelligenceEngine().analyze(_candles(trend="flat"))
    assert result.market_regime in ("sideways", "transitional")
    assert result.market_regime != "bullish"
    assert result.market_regime != "bearish"


def test_volume_anomaly_uses_only_preceding_candles():
    result = MarketIntelligenceEngine().analyze(
        _candles(last_volume="30")
    )
    assert result.volume_ratio == Decimal("3")
    assert result.volume_anomaly is True


def test_breakout_requires_closed_candle_volume_and_adx_confirmation():
    candles = _candles(last_volume="10", last_closed=False)
    last = candles[-1].model_copy(
        update={"close": Decimal("250"), "open": Decimal("249"), "high": Decimal("251")}
    )
    result = MarketIntelligenceEngine().analyze([*candles[:-1], last])
    assert result.breakout.status == "bullish_candidate"
    assert "latest_candle_not_confirmed_closed" in result.breakout.confirmation_reasons


def test_insufficient_history_returns_unknown_fields_without_crashing():
    result = MarketIntelligenceEngine().analyze(_candles(count=10))
    assert result.market_regime == "unknown"
    assert result.adx_14 is None
    assert result.volatility_regime == "unknown"
    assert result.condition_score is None


def test_parameters_reject_invalid_thresholds():
    with pytest.raises(ValueError, match="lookback"):
        MarketIntelligenceParameters(volatility_lookback=2)
