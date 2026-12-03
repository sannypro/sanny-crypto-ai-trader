"""Deterministic market regime, volatility, momentum and breakout analysis."""

from dataclasses import dataclass
from decimal import Decimal
from statistics import median
import time
from typing import Sequence

from sanny_crypto.analysis.engine import TechnicalIndicatorEngine
from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.intelligence.models import (
    BreakoutAnalysis,
    MarketIntelligenceResponse,
)


ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")


@dataclass(frozen=True, slots=True)
class MarketIntelligenceParameters:
    adx_period: int = 14
    adx_sideways_below: Decimal = Decimal("20")
    adx_trending_from: Decimal = Decimal("25")
    volatility_lookback: int = 30
    low_volatility_ratio: Decimal = Decimal("0.75")
    high_volatility_ratio: Decimal = Decimal("1.50")
    volume_period: int = 20
    volume_anomaly_ratio: Decimal = Decimal("2.0")
    breakout_lookback: int = 20
    breakout_volume_ratio: Decimal = Decimal("1.5")

    def __post_init__(self) -> None:
        if self.adx_period < 2 or self.volatility_lookback < 10:
            raise ValueError("ADX period must be >= 2 and volatility lookback >= 10.")
        if self.volume_period < 2 or self.breakout_lookback < 2:
            raise ValueError("Volume and breakout lookbacks must be >= 2.")
        if not ZERO < self.adx_sideways_below < self.adx_trending_from:
            raise ValueError("ADX thresholds must be positive and ordered.")
        if not ZERO < self.low_volatility_ratio < ONE < self.high_volatility_ratio:
            raise ValueError("Volatility ratios must bracket 1.0.")
        if self.volume_anomaly_ratio <= ONE or self.breakout_volume_ratio <= ZERO:
            raise ValueError("Volume thresholds are invalid.")


def _clamp(value: Decimal, minimum: Decimal, maximum: Decimal) -> Decimal:
    return min(max(value, minimum), maximum)


def _mean(values: Sequence[Decimal]) -> Decimal:
    return sum(values, ZERO) / Decimal(len(values))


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


def _wilder_average_sparse(
    values: Sequence[Decimal | None], period: int
) -> list[Decimal | None]:
    result: list[Decimal | None] = [None] * len(values)
    first = next((index for index, value in enumerate(values) if value is not None), None)
    if first is None or len(values) - first < period:
        return result
    seed_values = values[first : first + period]
    if any(value is None for value in seed_values):
        return result
    previous = _mean([value for value in seed_values if value is not None])
    seed_index = first + period - 1
    result[seed_index] = previous
    for index in range(seed_index + 1, len(values)):
        current = values[index]
        if current is None:
            continue
        previous = (previous * Decimal(period - 1) + current) / Decimal(period)
        result[index] = previous
    return result


def _directional_indicators(
    candles: Sequence[AnalysisCandle], period: int
) -> tuple[list[Decimal | None], list[Decimal | None], list[Decimal | None]]:
    true_ranges: list[Decimal] = []
    positive_dm: list[Decimal] = []
    negative_dm: list[Decimal] = []

    for index, candle in enumerate(candles):
        if index == 0:
            true_ranges.append(candle.high - candle.low)
            positive_dm.append(ZERO)
            negative_dm.append(ZERO)
            continue

        previous = candles[index - 1]
        upward = candle.high - previous.high
        downward = previous.low - candle.low
        positive_dm.append(upward if upward > downward and upward > ZERO else ZERO)
        negative_dm.append(downward if downward > upward and downward > ZERO else ZERO)
        true_ranges.append(
            max(
                candle.high - candle.low,
                abs(candle.high - previous.close),
                abs(candle.low - previous.close),
            )
        )

    atr = _wilder_average(true_ranges, period)
    smoothed_positive = _wilder_average(positive_dm, period)
    smoothed_negative = _wilder_average(negative_dm, period)
    plus_di: list[Decimal | None] = [None] * len(candles)
    minus_di: list[Decimal | None] = [None] * len(candles)
    dx: list[Decimal | None] = [None] * len(candles)

    for index, (range_value, positive, negative) in enumerate(
        zip(atr, smoothed_positive, smoothed_negative)
    ):
        if range_value is None or positive is None or negative is None or range_value == ZERO:
            continue
        plus_value = HUNDRED * positive / range_value
        minus_value = HUNDRED * negative / range_value
        plus_di[index] = plus_value
        minus_di[index] = minus_value
        denominator = plus_value + minus_value
        dx[index] = (
            HUNDRED * abs(plus_value - minus_value) / denominator
            if denominator > ZERO
            else ZERO
        )

    adx = _wilder_average_sparse(dx, period)
    return adx, plus_di, minus_di


def _atr_percentages(
    candles: Sequence[AnalysisCandle], atr_values: Sequence[Decimal | None]
) -> list[Decimal | None]:
    return [
        (atr / candle.close * HUNDRED) if atr is not None else None
        for candle, atr in zip(candles, atr_values)
    ]


class MarketIntelligenceEngine:
    """Build a read-only descriptive view from chronological OHLCV candles."""

    def __init__(
        self,
        parameters: MarketIntelligenceParameters | None = None,
        *,
        indicator_engine: TechnicalIndicatorEngine | None = None,
    ) -> None:
        self.parameters = parameters or MarketIntelligenceParameters()
        self.indicator_engine = indicator_engine or TechnicalIndicatorEngine()

    def analyze(self, candles: Sequence[AnalysisCandle]) -> MarketIntelligenceResponse:
        if not candles:
            raise ValueError("At least one candle is required.")
        points = self.indicator_engine.calculate(candles)
        latest_candle = candles[-1]
        latest_point = points[-1]
        params = self.parameters

        adx_values, plus_di_values, minus_di_values = _directional_indicators(
            candles, params.adx_period
        )
        adx = adx_values[-1]
        plus_di = plus_di_values[-1]
        minus_di = minus_di_values[-1]

        regime = "unknown"
        regime_confidence: Decimal | None = None
        ema_fast = latest_point.ema_21
        ema_slow = latest_point.ema_50
        if adx is not None and plus_di is not None and minus_di is not None:
            if adx < params.adx_sideways_below:
                regime = "sideways"
                regime_confidence = _clamp(
                    HUNDRED - adx * Decimal("2"), Decimal("50"), HUNDRED
                )
            elif (
                adx >= params.adx_trending_from
                and ema_fast is not None
                and ema_slow is not None
                and ema_fast > ema_slow
                and plus_di > minus_di
            ):
                regime = "bullish"
                regime_confidence = _clamp(
                    Decimal("55") + (adx - params.adx_trending_from) * Decimal("1.5"),
                    Decimal("55"),
                    Decimal("95"),
                )
            elif (
                adx >= params.adx_trending_from
                and ema_fast is not None
                and ema_slow is not None
                and ema_fast < ema_slow
                and minus_di > plus_di
            ):
                regime = "bearish"
                regime_confidence = _clamp(
                    Decimal("55") + (adx - params.adx_trending_from) * Decimal("1.5"),
                    Decimal("55"),
                    Decimal("95"),
                )
            else:
                regime = "transitional"
                regime_confidence = Decimal("50")

        atr_percentages = _atr_percentages(
            candles, [point.atr_14 for point in points]
        )
        atr_percent = atr_percentages[-1]
        prior_atr = [
            value for value in atr_percentages[-(params.volatility_lookback + 1) : -1]
            if value is not None
        ]
        atr_baseline = (
            Decimal(str(median(prior_atr))) if len(prior_atr) >= 10 else None
        )
        volatility_regime = "unknown"
        if atr_percent is not None and atr_baseline is not None and atr_baseline > ZERO:
            relative_volatility = atr_percent / atr_baseline
            if relative_volatility <= params.low_volatility_ratio:
                volatility_regime = "low"
            elif relative_volatility >= params.high_volatility_ratio:
                volatility_regime = "high"
            else:
                volatility_regime = "normal"

        momentum_parts: list[tuple[Decimal, Decimal]] = []
        if latest_point.rsi_14 is not None:
            momentum_parts.append(
                (_clamp((latest_point.rsi_14 - Decimal("50")) * Decimal("2"), -HUNDRED, HUNDRED),
                 Decimal("0.45"))
            )
        if latest_point.ema_21 is not None and latest_point.atr_14 not in (None, ZERO):
            ema_component = (
                (latest_candle.close - latest_point.ema_21)
                / latest_point.atr_14
                * Decimal("20")
            )
            momentum_parts.append((_clamp(ema_component, -HUNDRED, HUNDRED), Decimal("0.30")))
        if (
            latest_point.macd_histogram is not None
            and latest_point.atr_14 not in (None, ZERO)
        ):
            macd_component = (
                latest_point.macd_histogram / latest_point.atr_14 * HUNDRED
            )
            momentum_parts.append((_clamp(macd_component, -HUNDRED, HUNDRED), Decimal("0.25")))

        momentum_score = None
        if momentum_parts:
            weight_total = sum((weight for _, weight in momentum_parts), ZERO)
            momentum_score = sum(
                (value * weight for value, weight in momentum_parts), ZERO
            ) / weight_total
        if momentum_score is None:
            momentum_label = "unknown"
        elif momentum_score >= 50:
            momentum_label = "strong_bullish"
        elif momentum_score >= 20:
            momentum_label = "bullish"
        elif momentum_score <= -50:
            momentum_label = "strong_bearish"
        elif momentum_score <= -20:
            momentum_label = "bearish"
        else:
            momentum_label = "neutral"

        prior_volumes = [
            candle.volume
            for candle in candles[-(params.volume_period + 1) : -1]
        ]
        volume_ratio = None
        volume_anomaly = None
        if len(prior_volumes) == params.volume_period:
            average_volume = _mean(prior_volumes)
            if average_volume > ZERO:
                volume_ratio = latest_candle.volume / average_volume
                volume_anomaly = volume_ratio >= params.volume_anomaly_ratio

        reference_high = None
        reference_low = None
        breakout = BreakoutAnalysis(status="none")
        if len(candles) > params.breakout_lookback:
            prior_candles = candles[-(params.breakout_lookback + 1) : -1]
            reference_high = max(candle.high for candle in prior_candles)
            reference_low = min(candle.low for candle in prior_candles)
            direction = (
                "bullish"
                if latest_candle.close > reference_high
                else "bearish" if latest_candle.close < reference_low else None
            )
            if direction is not None:
                candle_closed = latest_candle.is_closed is True
                adx_threshold_met = adx is not None and adx >= params.adx_sideways_below
                reasons: list[str] = []
                if not candle_closed:
                    reasons.append("latest_candle_not_confirmed_closed")
                if volume_ratio is None:
                    reasons.append("volume_baseline_unavailable")
                elif volume_ratio < params.breakout_volume_ratio:
                    reasons.append("volume_confirmation_missing")
                if not adx_threshold_met:
                    reasons.append("adx_confirmation_missing")
                is_confirmed = (
                    candle_closed
                    and volume_ratio is not None
                    and volume_ratio >= params.breakout_volume_ratio
                    and adx_threshold_met
                )
                breakout = BreakoutAnalysis(
                    status=f"{direction}_{'confirmed' if is_confirmed else 'candidate'}",
                    reference_high=reference_high,
                    reference_low=reference_low,
                    volume_ratio=volume_ratio,
                    adx_threshold_met=adx_threshold_met,
                    candle_closed=candle_closed,
                    confirmation_reasons=reasons,
                )

        factors: list[str] = []
        if regime in ("bullish", "bearish"):
            factors.append(f"directional_trend:{regime}")
        elif regime == "sideways":
            factors.append("weak_trend_strength:sideways")
        elif regime == "transitional":
            factors.append("trend_alignment_not_confirmed")
        if volatility_regime != "unknown":
            factors.append(f"volatility:{volatility_regime}")
        if volume_anomaly:
            factors.append("volume_spike_vs_prior_average")
        if breakout.status.endswith("confirmed"):
            factors.append("breakout_confirmed_by_close_volume_and_adx")
        elif breakout.status.endswith("candidate"):
            factors.append("breakout_candidate_needs_confirmation")

        condition_score: int | None = None
        if regime != "unknown":
            score = 30 if regime in ("bullish", "bearish") else 20 if regime == "sideways" else 15
            if momentum_score is not None:
                aligned = (
                    (regime == "bullish" and momentum_score > 0)
                    or (regime == "bearish" and momentum_score < 0)
                    or (regime == "sideways" and abs(momentum_score) < 20)
                )
                score += 25 if aligned else 8 if abs(momentum_score) < 20 else 0
            if volatility_regime == "normal":
                score += 20
            elif volatility_regime == "low":
                score += 14
            elif volatility_regime == "high":
                score += 6
            if volume_ratio is not None:
                score += 15 if volume_ratio >= params.breakout_volume_ratio else 10 if volume_ratio >= ONE else 5
            if breakout.status.endswith("confirmed"):
                score += 10
            elif breakout.status.endswith("candidate"):
                score += 5
            condition_score = min(score, 100)

        return MarketIntelligenceResponse(
            pair=latest_candle.pair,
            interval=latest_candle.interval,
            candle_count=len(candles),
            generated_at_ms=int(time.time() * 1000),
            market_regime=regime,
            regime_confidence=regime_confidence,
            adx_14=adx,
            plus_di_14=plus_di,
            minus_di_14=minus_di,
            volatility_regime=volatility_regime,
            atr_percent=atr_percent,
            atr_baseline_percent=atr_baseline,
            momentum_score=momentum_score,
            momentum_label=momentum_label,
            volume_ratio=volume_ratio,
            volume_anomaly=volume_anomaly,
            breakout=breakout,
            condition_score=condition_score,
            factors=factors,
        )
