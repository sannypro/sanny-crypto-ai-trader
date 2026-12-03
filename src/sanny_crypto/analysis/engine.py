"""Pure-Python Decimal technical indicators with explicit warm-up behavior."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

from sanny_crypto.analysis.models import AnalysisCandle, IndicatorPoint


ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")


@dataclass(frozen=True, slots=True)
class IndicatorParameters:
    sma_period: int = 20
    ema_fast_period: int = 12
    ema_slow_period: int = 26
    ema_signal_period: int = 9
    rsi_period: int = 14
    bollinger_period: int = 20
    bollinger_stddev: Decimal = Decimal("2")
    atr_period: int = 14
    vwap_period: int = 20

    def __post_init__(self) -> None:
        periods = (
            self.sma_period,
            self.ema_fast_period,
            self.ema_slow_period,
            self.ema_signal_period,
            self.rsi_period,
            self.bollinger_period,
            self.atr_period,
            self.vwap_period,
        )
        if any(period < 1 for period in periods):
            raise ValueError("Indicator periods must be positive integers.")
        if self.ema_fast_period >= self.ema_slow_period:
            raise ValueError("MACD fast EMA period must be smaller than slow EMA period.")
        if self.bollinger_stddev <= ZERO:
            raise ValueError("Bollinger standard-deviation multiplier must be positive.")


def _mean(values: Sequence[Decimal]) -> Decimal:
    return sum(values, ZERO) / Decimal(len(values))


def _sma(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    result: list[Decimal | None] = [None] * len(values)
    if period > len(values):
        return result
    rolling_sum = sum(values[:period], ZERO)
    result[period - 1] = rolling_sum / Decimal(period)
    for index in range(period, len(values)):
        rolling_sum += values[index] - values[index - period]
        result[index] = rolling_sum / Decimal(period)
    return result


def _ema(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    result: list[Decimal | None] = [None] * len(values)
    if period > len(values):
        return result
    previous = _mean(values[:period])
    result[period - 1] = previous
    alpha = Decimal("2") / Decimal(period + 1)
    for index in range(period, len(values)):
        previous = (values[index] - previous) * alpha + previous
        result[index] = previous
    return result


def _ema_nullable(values: Sequence[Decimal | None], period: int) -> list[Decimal | None]:
    result: list[Decimal | None] = [None] * len(values)
    first_valid = next((index for index, value in enumerate(values) if value is not None), None)
    if first_valid is None:
        return result
    valid_values = [value for value in values[first_valid:] if value is not None]
    calculated = _ema(valid_values, period)
    for offset, value in enumerate(calculated):
        result[first_valid + offset] = value
    return result


def _rsi(closes: Sequence[Decimal], period: int) -> list[Decimal | None]:
    result: list[Decimal | None] = [None] * len(closes)
    if len(closes) <= period:
        return result

    gains: list[Decimal] = []
    losses: list[Decimal] = []
    for previous, current in zip(closes, closes[1:]):
        difference = current - previous
        gains.append(max(difference, ZERO))
        losses.append(max(-difference, ZERO))

    average_gain = _mean(gains[:period])
    average_loss = _mean(losses[:period])

    def value(gain: Decimal, loss: Decimal) -> Decimal:
        if loss == ZERO:
            return HUNDRED if gain > ZERO else Decimal("50")
        relative_strength = gain / loss
        return HUNDRED - HUNDRED / (ONE + relative_strength)

    result[period] = value(average_gain, average_loss)
    for index in range(period + 1, len(closes)):
        average_gain = (
            average_gain * Decimal(period - 1) + gains[index - 1]
        ) / Decimal(period)
        average_loss = (
            average_loss * Decimal(period - 1) + losses[index - 1]
        ) / Decimal(period)
        result[index] = value(average_gain, average_loss)
    return result


def _bollinger(
    closes: Sequence[Decimal],
    period: int,
    multiplier: Decimal,
) -> tuple[list[Decimal | None], list[Decimal | None], list[Decimal | None]]:
    middle = _sma(closes, period)
    upper: list[Decimal | None] = [None] * len(closes)
    lower: list[Decimal | None] = [None] * len(closes)
    for index in range(period - 1, len(closes)):
        window = closes[index - period + 1 : index + 1]
        mean = middle[index]
        if mean is None:
            continue
        variance = _mean([(item - mean) ** 2 for item in window])
        deviation = variance.sqrt()
        upper[index] = mean + multiplier * deviation
        lower[index] = mean - multiplier * deviation
    return upper, middle, lower


def _true_ranges(candles: Sequence[AnalysisCandle]) -> list[Decimal]:
    result: list[Decimal] = []
    for index, candle in enumerate(candles):
        if index == 0:
            result.append(candle.high - candle.low)
            continue
        previous_close = candles[index - 1].close
        result.append(
            max(
                candle.high - candle.low,
                abs(candle.high - previous_close),
                abs(candle.low - previous_close),
            )
        )
    return result


def _wilder_average(values: Sequence[Decimal], period: int) -> list[Decimal | None]:
    result: list[Decimal | None] = [None] * len(values)
    if len(values) < period:
        return result
    previous = _mean(values[:period])
    result[period - 1] = previous
    for index in range(period, len(values)):
        previous = (previous * Decimal(period - 1) + values[index]) / Decimal(period)
        result[index] = previous
    return result


def _rolling_vwap(candles: Sequence[AnalysisCandle], period: int) -> list[Decimal | None]:
    result: list[Decimal | None] = [None] * len(candles)
    for index in range(period - 1, len(candles)):
        window = candles[index - period + 1 : index + 1]
        total_volume = sum((item.volume for item in window), ZERO)
        if total_volume == ZERO:
            continue
        weighted = sum(
            (
                (item.high + item.low + item.close) / Decimal("3") * item.volume
                for item in window
            ),
            ZERO,
        )
        result[index] = weighted / total_volume
    return result


class TechnicalIndicatorEngine:
    """Calculate deterministic indicators; never turns them into trading orders."""

    def __init__(self, parameters: IndicatorParameters | None = None) -> None:
        self.parameters = parameters or IndicatorParameters()

    @staticmethod
    def _validate(candles: Sequence[AnalysisCandle]) -> None:
        if not candles:
            raise ValueError("At least one candle is required.")
        previous_timestamp = -1
        expected_pair = candles[0].pair
        expected_interval = candles[0].interval
        for candle in candles:
            if candle.pair != expected_pair or candle.interval != expected_interval:
                raise ValueError("All candles must use the same pair and interval.")
            if candle.timestamp <= previous_timestamp:
                raise ValueError("Candles must have unique, strictly increasing timestamps.")
            if candle.high < max(candle.open, candle.close, candle.low):
                raise ValueError("Candle high is inconsistent with OHLC values.")
            if candle.low > min(candle.open, candle.close, candle.high):
                raise ValueError("Candle low is inconsistent with OHLC values.")
            previous_timestamp = candle.timestamp

    def calculate(self, candles: Sequence[AnalysisCandle]) -> list[IndicatorPoint]:
        self._validate(candles)
        params = self.parameters
        closes = [candle.close for candle in candles]

        sma_values = _sma(closes, params.sma_period)
        ema_fast = _ema(closes, params.ema_fast_period)
        ema_slow = _ema(closes, params.ema_slow_period)
        ema_9 = _ema(closes, 9)
        ema_21 = _ema(closes, 21)
        ema_50 = _ema(closes, 50)
        macd_line: list[Decimal | None] = [
            fast - slow if fast is not None and slow is not None else None
            for fast, slow in zip(ema_fast, ema_slow)
        ]
        macd_signal = _ema_nullable(macd_line, params.ema_signal_period)
        macd_histogram = [
            line - signal if line is not None and signal is not None else None
            for line, signal in zip(macd_line, macd_signal)
        ]
        rsi_values = _rsi(closes, params.rsi_period)
        bollinger_upper, bollinger_middle, bollinger_lower = _bollinger(
            closes, params.bollinger_period, params.bollinger_stddev
        )
        atr_values = _wilder_average(_true_ranges(candles), params.atr_period)
        vwap_values = _rolling_vwap(candles, params.vwap_period)

        points: list[IndicatorPoint] = []
        for index, candle in enumerate(candles):
            points.append(
                IndicatorPoint(
                    timestamp=candle.timestamp,
                    close=candle.close,
                    sma_20=sma_values[index],
                    ema_9=ema_9[index],
                    ema_21=ema_21[index],
                    ema_50=ema_50[index],
                    rsi_14=rsi_values[index],
                    macd_line=macd_line[index],
                    macd_signal=macd_signal[index],
                    macd_histogram=macd_histogram[index],
                    bollinger_upper=bollinger_upper[index],
                    bollinger_middle=bollinger_middle[index],
                    bollinger_lower=bollinger_lower[index],
                    atr_14=atr_values[index],
                    rolling_vwap_20=vwap_values[index],
                )
            )
        return points
