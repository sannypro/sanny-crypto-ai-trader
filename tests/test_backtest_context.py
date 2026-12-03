from decimal import Decimal

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.backtest.engine import (
    INTELLIGENCE_CONTEXT_CANDLES,
    ShortTermBacktestEngine,
)


def candle(pair, interval, index, duration):
    price = Decimal("100") + Decimal(index) / Decimal("100")
    return AnalysisCandle(
        pair=pair, interval=interval, timestamp=index * duration,
        open=price, high=price + Decimal("1"), low=price - Decimal("1"),
        close=price + Decimal("0.2"), volume=Decimal("1000"), is_closed=True,
    )


def test_intelligence_context_is_bounded_and_ends_at_signal_candle():
    rows = [candle("btc_jpy", "1min", i, 60_000) for i in range(1000)]
    result = ShortTermBacktestEngine._intelligence_context(rows, 999)
    assert len(result) == INTELLIGENCE_CONTEXT_CANDLES
    assert result[0].timestamp == rows[-INTELLIGENCE_CONTEXT_CANDLES].timestamp
    assert result[-1].timestamp == rows[-1].timestamp


def test_intelligence_context_uses_available_warmup_when_early_in_history():
    rows = [candle("btc_jpy", "1min", i, 60_000) for i in range(100)]
    result = ShortTermBacktestEngine._intelligence_context(rows, 49)
    assert len(result) == 50
    assert result[-1].timestamp == rows[49].timestamp
