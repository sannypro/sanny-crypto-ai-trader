"""Read-only historical data coverage and freshness checks for walk-forward research."""
from decimal import Decimal

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.analysis.engine import TechnicalIndicatorEngine
from sanny_crypto.backtest.engine import INTERVAL_MS
from sanny_crypto.selection.models import SelectionDataReadinessResponse

REQUIRED_COUNTS = {"1min": 9600, "5min": 1920, "15min": 640}
MINIMUM_COMMON_COVERAGE_MINUTES = 9585
MAX_GAP_MULTIPLIER = 3
MAX_LATEST_1M_AGE_SECONDS = 300
MIN_COMMON_OVERLAP_END_AGE_SECONDS = 15 * 60
MAX_COMMON_OVERLAP_END_AGE_SECONDS = 30 * 60
MAX_COMMON_OVERLAP_START_SKEW_SECONDS = 30 * 60
FRESHNESS_ONLY_BLOCKERS = frozenset({
    "latest_1min_candle_is_stale",
    "latest_1min_close_timestamp_is_in_the_future",
    "latest_5min_close_timestamp_is_in_the_future",
    "latest_15min_close_timestamp_is_in_the_future",
    "latest_common_timeframe_close_is_stale",
})


def requires_historical_backfill(readiness: SelectionDataReadinessResponse) -> bool:
    """Return True only when missing/invalid history can be fixed by old-day backfill.

    A latest-candle freshness/future-timestamp blocker belongs to the recent-candle
    refresh path. Fetching old UTC days cannot make the latest candle newer.
    If any independent history/count/gap/validation blocker exists, backfill remains
    eligible even when a freshness blocker is also present.
    """
    reasons = readiness.blocking_reasons
    if "latest_common_timeframe_close_is_stale" in reasons:
        # The overlap shortfall is caused by a recent trailing-edge delay, not
        # missing old-day history. Keep independent count/gap/validation blockers.
        reasons = tuple(
            reason for reason in reasons
            if not reason.startswith("insufficient_common_timeframe_overlap")
        )
    return any(reason not in FRESHNESS_ONLY_BLOCKERS for reason in reasons)


def _recent_common_overlap_edge_is_stale(
    available_ranges: list[tuple[int, int]],
    *,
    now_ms: int,
) -> bool:
    if len(available_ranges) != 3:
        return False
    starts = [start for start, _ in available_ranges]
    common_end = min(end for _, end in available_ranges)
    end_age_seconds = (now_ms - common_end) / 1000
    start_skew_seconds = (max(starts) - min(starts)) / 1000
    # A stale trailing edge is the sole cause only when the newest start still
    # leaves enough history if the common end were fresh at now_ms. Otherwise the
    # short overlap also contains a genuine start-of-history deficit.
    available_history_if_fresh = now_ms - max(starts)
    return (
        MIN_COMMON_OVERLAP_END_AGE_SECONDS < end_age_seconds
        <= MAX_COMMON_OVERLAP_END_AGE_SECONDS
        and start_skew_seconds <= MAX_COMMON_OVERLAP_START_SKEW_SECONDS
        and available_history_if_fresh
        >= MINIMUM_COMMON_COVERAGE_MINUTES * 60_000
    )


class SelectionDataReadiness:
    @staticmethod
    def _gaps(rows: list[AnalysisCandle], interval: str) -> int:
        maximum_gap = INTERVAL_MS[interval] * MAX_GAP_MULTIPLIER
        return sum(
            1 for previous, current in zip(rows, rows[1:])
            if current.timestamp - previous.timestamp > maximum_gap
        )

    def evaluate(
        self,
        pair: str,
        frames: dict[str, list[AnalysisCandle]],
        *,
        now_ms: int,
    ) -> SelectionDataReadinessResponse:
        normalized = pair.strip().lower()
        one = list(frames.get("1min", []))
        five = list(frames.get("5min", []))
        fifteen = list(frames.get("15min", []))
        counts = {"1min": len(one), "5min": len(five), "15min": len(fifteen)}
        rows = {"1min": one, "5min": five, "15min": fifteen}
        gaps = {
            name: self._gaps(items, name) for name, items in rows.items()
        }
        reasons: list[str] = []
        for interval, minimum in REQUIRED_COUNTS.items():
            if counts[interval] < minimum:
                reasons.append(
                    f"insufficient_{interval}_candles:{counts[interval]}_of_{minimum}"
                )
        for interval, items in rows.items():
            if items:
                if any(
                    item.pair != normalized
                    or item.interval != interval
                    or item.is_closed is not True
                    for item in items
                ):
                    reasons.append(f"invalid_or_unclosed_{interval}_candles")
                if any(
                    current.timestamp <= previous.timestamp
                    for previous, current in zip(items, items[1:])
                ):
                    reasons.append(f"non_monotonic_{interval}_timestamps")
                if gaps[interval]:
                    reasons.append(f"large_{interval}_candle_gaps:{gaps[interval]}")
                try:
                    TechnicalIndicatorEngine._validate(items)
                except ValueError:
                    reasons.append(f"invalid_ohlc_{interval}_candles")
        available_ranges = [
            (items[0].timestamp, items[-1].timestamp + INTERVAL_MS[interval])
            for interval, items in rows.items() if items
        ]
        common_coverage_minutes = None
        if len(available_ranges) == 3:
            common_start = max(start for start, _ in available_ranges)
            common_end = min(end for _, end in available_ranges)
            common_coverage_minutes = max(0, common_end - common_start) // 60_000
            if common_coverage_minutes < MINIMUM_COMMON_COVERAGE_MINUTES:
                reasons.append(
                    "insufficient_common_timeframe_overlap:"
                    f"{common_coverage_minutes}_of_{MINIMUM_COMMON_COVERAGE_MINUTES}_minutes"
                )
                if _recent_common_overlap_edge_is_stale(
                    available_ranges, now_ms=now_ms,
                ):
                    reasons.append("latest_common_timeframe_close_is_stale")

        latest_close_by_interval = {
            interval: (
                items[-1].timestamp + INTERVAL_MS[interval] if items else None
            )
            for interval, items in rows.items()
        }
        latest_age_by_interval = {
            interval: (
                Decimal(max(0, now_ms - close_ms)) / Decimal("1000")
                if close_ms is not None else None
            )
            for interval, close_ms in latest_close_by_interval.items()
        }
        latest_close = latest_close_by_interval["1min"]
        latest_age = latest_age_by_interval["1min"]

        if latest_close is None:
            reasons.append("no_closed_1min_candle_history")
        for interval, close_ms in latest_close_by_interval.items():
            if close_ms is not None and now_ms < close_ms:
                reasons.append(f"latest_{interval}_close_timestamp_is_in_the_future")
        if (
            latest_age is not None
            and latest_age > MAX_LATEST_1M_AGE_SECONDS
            and latest_close is not None
            and now_ms >= latest_close
        ):
            reasons.append("latest_1min_candle_is_stale")

        gap_reasons = any(gaps.values()) or any(
            reason.startswith(("invalid_or_unclosed_", "non_monotonic_"))
            or reason.startswith("invalid_ohlc_")
            for reason in reasons
        )
        stale_reasons = any(
            reason in {
                "latest_1min_close_timestamp_is_in_the_future",
                "latest_5min_close_timestamp_is_in_the_future",
                "latest_15min_close_timestamp_is_in_the_future",
                "latest_1min_candle_is_stale",
                "latest_common_timeframe_close_is_stale",
            }
            for reason in reasons
        )
        missing_reasons = any(reason.startswith("insufficient_") for reason in reasons)
        status = (
            "gapped_data" if gap_reasons
            else "stale_data" if stale_reasons
            else "insufficient_data" if missing_reasons
            else "ready"
        )
        readiness_code = {
            "ready": "READY",
            "insufficient_data": "PENDING_DATA",
            "stale_data": "STALE_DATA",
            "gapped_data": "DATA_GAP",
        }[status]
        return SelectionDataReadinessResponse(
            pair=normalized,
            generated_at_ms=now_ms,
            status=status,
            readiness_code=readiness_code,
            eligible_for_walk_forward=status == "ready",
            observed_1m_candles=counts["1min"],
            observed_5m_candles=counts["5min"],
            observed_15m_candles=counts["15min"],
            latest_1m_close_timestamp_ms=latest_close,
            latest_1m_age_seconds=latest_age,
            latest_5m_close_timestamp_ms=latest_close_by_interval["5min"],
            latest_5m_age_seconds=latest_age_by_interval["5min"],
            latest_15m_close_timestamp_ms=latest_close_by_interval["15min"],
            latest_15m_age_seconds=latest_age_by_interval["15min"],
            one_minute_gap_count=gaps["1min"],
            five_minute_gap_count=gaps["5min"],
            fifteen_minute_gap_count=gaps["15min"],
            first_1m_timestamp_ms=one[0].timestamp if one else None,
            last_1m_timestamp_ms=one[-1].timestamp if one else None,
            common_coverage_minutes=common_coverage_minutes,
            blocking_reasons=reasons,
        )

    def evaluate_summary(
        self,
        pair: str,
        summary: dict[str, dict[str, int | None]],
        *,
        now_ms: int,
    ) -> SelectionDataReadinessResponse:
        """Evaluate compact database-side candle statistics without loading candle rows."""
        normalized = pair.strip().lower()
        intervals = ("1min", "5min", "15min")
        rows = {name: summary.get(name, {}) for name in intervals}
        counts = {
            name: int(rows[name].get("candle_count", 0) or 0)
            for name in intervals
        }
        gaps = {
            name: int(rows[name].get("gap_count", 0) or 0)
            for name in intervals
        }
        reasons: list[str] = []
        for interval, minimum in REQUIRED_COUNTS.items():
            if counts[interval] < minimum:
                reasons.append(
                    f"insufficient_{interval}_candles:{counts[interval]}_of_{minimum}"
                )
            if int(rows[interval].get("invalid_or_unclosed_count", 0) or 0):
                reasons.append(f"invalid_or_unclosed_{interval}_candles")
            if int(rows[interval].get("non_monotonic_count", 0) or 0):
                reasons.append(f"non_monotonic_{interval}_timestamps")
            if gaps[interval]:
                reasons.append(f"large_{interval}_candle_gaps:{gaps[interval]}")
            if int(rows[interval].get("invalid_ohlc_count", 0) or 0):
                reasons.append(f"invalid_ohlc_{interval}_candles")

        available_ranges = [
            (
                int(rows[interval]["first_ts"]),
                int(rows[interval]["last_ts"]) + INTERVAL_MS[interval],
            )
            for interval in intervals
            if counts[interval] > 0
            and rows[interval].get("first_ts") is not None
            and rows[interval].get("last_ts") is not None
        ]
        common_coverage_minutes = None
        if len(available_ranges) == 3:
            common_start = max(start for start, _ in available_ranges)
            common_end = min(end for _, end in available_ranges)
            common_coverage_minutes = max(0, common_end - common_start) // 60_000
            if common_coverage_minutes < MINIMUM_COMMON_COVERAGE_MINUTES:
                reasons.append(
                    "insufficient_common_timeframe_overlap:"
                    f"{common_coverage_minutes}_of_{MINIMUM_COMMON_COVERAGE_MINUTES}_minutes"
                )
                if _recent_common_overlap_edge_is_stale(
                    available_ranges, now_ms=now_ms,
                ):
                    reasons.append("latest_common_timeframe_close_is_stale")

        latest_close_by_interval = {
            interval: (
                int(rows[interval]["last_ts"]) + INTERVAL_MS[interval]
                if counts[interval] > 0 and rows[interval].get("last_ts") is not None
                else None
            )
            for interval in intervals
        }
        latest_age_by_interval = {
            interval: (
                Decimal(max(0, now_ms - close_ms)) / Decimal("1000")
                if close_ms is not None else None
            )
            for interval, close_ms in latest_close_by_interval.items()
        }
        latest_close = latest_close_by_interval["1min"]
        latest_age = latest_age_by_interval["1min"]

        if latest_close is None:
            reasons.append("no_closed_1min_candle_history")
        for interval, close_ms in latest_close_by_interval.items():
            if close_ms is not None and now_ms < close_ms:
                reasons.append(f"latest_{interval}_close_timestamp_is_in_the_future")
        if (
            latest_age is not None
            and latest_age > MAX_LATEST_1M_AGE_SECONDS
            and latest_close is not None
            and now_ms >= latest_close
        ):
            reasons.append("latest_1min_candle_is_stale")

        gap_reasons = any(gaps.values()) or any(
            reason.startswith(("invalid_or_unclosed_", "non_monotonic_"))
            or reason.startswith("invalid_ohlc_")
            for reason in reasons
        )
        stale_reasons = any(
            reason in {
                "latest_1min_close_timestamp_is_in_the_future",
                "latest_5min_close_timestamp_is_in_the_future",
                "latest_15min_close_timestamp_is_in_the_future",
                "latest_1min_candle_is_stale",
                "latest_common_timeframe_close_is_stale",
            }
            for reason in reasons
        )
        missing_reasons = any(reason.startswith("insufficient_") for reason in reasons)
        status = (
            "gapped_data" if gap_reasons
            else "stale_data" if stale_reasons
            else "insufficient_data" if missing_reasons
            else "ready"
        )
        readiness_code = {
            "ready": "READY",
            "insufficient_data": "PENDING_DATA",
            "stale_data": "STALE_DATA",
            "gapped_data": "DATA_GAP",
        }[status]
        return SelectionDataReadinessResponse(
            pair=normalized,
            generated_at_ms=now_ms,
            status=status,
            readiness_code=readiness_code,
            eligible_for_walk_forward=status == "ready",
            observed_1m_candles=counts["1min"],
            observed_5m_candles=counts["5min"],
            observed_15m_candles=counts["15min"],
            latest_1m_close_timestamp_ms=latest_close,
            latest_1m_age_seconds=latest_age,
            latest_5m_close_timestamp_ms=latest_close_by_interval["5min"],
            latest_5m_age_seconds=latest_age_by_interval["5min"],
            latest_15m_close_timestamp_ms=latest_close_by_interval["15min"],
            latest_15m_age_seconds=latest_age_by_interval["15min"],
            one_minute_gap_count=gaps["1min"],
            five_minute_gap_count=gaps["5min"],
            fifteen_minute_gap_count=gaps["15min"],
            first_1m_timestamp_ms=(
                int(rows["1min"]["first_ts"])
                if rows["1min"].get("first_ts") is not None else None
            ),
            last_1m_timestamp_ms=(
                int(rows["1min"]["last_ts"])
                if rows["1min"].get("last_ts") is not None else None
            ),
            common_coverage_minutes=common_coverage_minutes,
            blocking_reasons=reasons,
        )

