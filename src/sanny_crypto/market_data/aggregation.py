"""Trade-driven OHLCV aggregation for short and long market intervals."""

from decimal import Decimal
from typing import Literal

from sanny_crypto.market_data.models import AggregatedCandle


_INTERVAL_MS: dict[str, int] = {
    "1min": 60_000,
    "5min": 300_000,
    "15min": 900_000,
    "1hour": 3_600_000,
    "4hour": 14_400_000,
    "1day": 86_400_000,
}
CandleIntervalName = Literal["1min", "5min", "15min", "1hour", "4hour", "1day"]


class CandleAggregator:
    """Maintains one open candle per pair and interval; gaps are not fabricated."""

    def __init__(self, intervals: tuple[CandleIntervalName, ...] = ("1min", "5min", "15min")) -> None:
        if not intervals or any(interval not in _INTERVAL_MS for interval in intervals):
            raise ValueError("At least one supported candle interval is required.")
        self.intervals = intervals
        self._current: dict[tuple[str, str], AggregatedCandle] = {}

    def add_trade(
        self,
        *,
        pair: str,
        price: Decimal,
        amount: Decimal,
        timestamp_ms: int,
    ) -> list[AggregatedCandle]:
        if price <= 0 or amount <= 0 or timestamp_ms < 0:
            raise ValueError("Trade price and amount must be positive; timestamp must be non-negative.")

        completed: list[AggregatedCandle] = []
        for interval in self.intervals:
            duration = _INTERVAL_MS[interval]
            bucket = (timestamp_ms // duration) * duration
            key = (pair, interval)
            current = self._current.get(key)

            if current is None or bucket > current.timestamp:
                if current is not None:
                    completed.append(current.model_copy(update={"is_closed": True}))
                self._current[key] = AggregatedCandle(
                    pair=pair,
                    interval=interval,
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=amount,
                    timestamp=bucket,
                    is_closed=False,
                )
                continue

            if bucket < current.timestamp:
                continue

            self._current[key] = current.model_copy(
                update={
                    "high": max(current.high, price),
                    "low": min(current.low, price),
                    "close": price,
                    "volume": current.volume + amount,
                }
            )

        completed.extend(self.current(pair))
        return completed

    def current(self, pair: str | None = None) -> list[AggregatedCandle]:
        values = [
            candle
            for (candle_pair, _), candle in self._current.items()
            if pair is None or candle_pair == pair
        ]
        return sorted(values, key=lambda candle: (candle.pair, candle.interval))
