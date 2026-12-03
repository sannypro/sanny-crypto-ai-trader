"""Transparent pivot-based support and resistance level detection."""

from decimal import Decimal
from typing import Literal

from sanny_crypto.analysis.models import AnalysisCandle, PriceLevel


def _cluster_levels(
    candidates: list[tuple[Decimal, int]],
    *,
    kind: Literal["support", "resistance"],
    reference_price: Decimal,
    tolerance_bps: Decimal,
    max_levels: int,
) -> list[PriceLevel]:
    clusters: list[list[tuple[Decimal, int]]] = []
    for candidate in sorted(candidates, key=lambda item: item[0]):
        price = candidate[0]
        if not clusters:
            clusters.append([candidate])
            continue
        current_average = sum((item[0] for item in clusters[-1]), Decimal("0")) / Decimal(
            len(clusters[-1])
        )
        difference_bps = abs(price - current_average) / current_average * Decimal("10000")
        if difference_bps <= tolerance_bps:
            clusters[-1].append(candidate)
        else:
            clusters.append([candidate])

    levels: list[PriceLevel] = []
    for cluster in clusters:
        level_price = sum((item[0] for item in cluster), Decimal("0")) / Decimal(len(cluster))
        distance = abs(level_price - reference_price) / reference_price * Decimal("100")
        levels.append(
            PriceLevel(
                kind=kind,
                price=level_price,
                touches=len(cluster),
                distance_pct=distance,
                last_seen_timestamp=max(item[1] for item in cluster),
            )
        )
    levels.sort(key=lambda item: item.distance_pct)
    return levels[:max_levels]


def find_support_resistance(
    candles: list[AnalysisCandle],
    *,
    left_bars: int = 3,
    right_bars: int = 3,
    lookback: int = 120,
    tolerance_bps: Decimal = Decimal("35"),
    max_levels: int = 5,
) -> tuple[list[PriceLevel], list[PriceLevel]]:
    """Return nearest pivot supports/resistances; levels are descriptive, not signals."""
    if left_bars < 1 or right_bars < 1 or lookback < left_bars + right_bars + 1:
        raise ValueError("Pivot and lookback settings are inconsistent.")
    if tolerance_bps < 0 or max_levels < 1:
        raise ValueError("Level tolerance and maximum level count are invalid.")
    if not candles:
        return [], []

    selected = candles[-lookback:]
    latest_close = selected[-1].close
    support_candidates: list[tuple[Decimal, int]] = []
    resistance_candidates: list[tuple[Decimal, int]] = []

    for index in range(left_bars, len(selected) - right_bars):
        candle = selected[index]
        left = selected[index - left_bars : index]
        right = selected[index + 1 : index + right_bars + 1]
        if all(candle.low < other.low for other in (*left, *right)):
            if candle.low < latest_close:
                support_candidates.append((candle.low, candle.timestamp))
        if all(candle.high > other.high for other in (*left, *right)):
            if candle.high > latest_close:
                resistance_candidates.append((candle.high, candle.timestamp))

    supports = _cluster_levels(
        support_candidates,
        kind="support",
        reference_price=latest_close,
        tolerance_bps=tolerance_bps,
        max_levels=max_levels,
    )
    resistances = _cluster_levels(
        resistance_candidates,
        kind="resistance",
        reference_price=latest_close,
        tolerance_bps=tolerance_bps,
        max_levels=max_levels,
    )
    return supports, resistances
