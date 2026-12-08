from decimal import Decimal

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.selection.coverage import REQUIRED_COUNTS, SelectionDataReadiness

NOW = 1_800_000_000_000


def candle(pair, interval, timestamp, duration):
    return AnalysisCandle(
        pair=pair, interval=interval, timestamp=timestamp,
        open=Decimal("100"), high=Decimal("101"), low=Decimal("99"),
        close=Decimal("100.5"), volume=Decimal("1000"), is_closed=True,
    )


def complete_frames(pair="btc_jpy", now_ms=NOW):
    frames = {}
    for interval, duration, count in (
        ("1min", 60_000, 9600),
        ("5min", 300_000, 1920),
        ("15min", 900_000, 640),
    ):
        last_timestamp = now_ms - 2 * duration
        first_timestamp = last_timestamp - (count - 1) * duration
        frames[interval] = [
            candle(pair, interval, first_timestamp + index * duration, duration)
            for index in range(count)
        ]
    return frames


def test_readiness_passes_complete_fresh_continuous_timeframes():
    result = SelectionDataReadiness().evaluate(
        "btc_jpy", complete_frames(), now_ms=NOW,
    )
    assert result.status == "ready"
    assert result.eligible_for_walk_forward is True
    assert result.observed_1m_candles == 9600
    assert result.observed_5m_candles == 1920
    assert result.observed_15m_candles == 640
    assert result.minimum_required_5m_candles == 1920
    assert result.minimum_required_15m_candles == 640
    assert result.common_coverage_minutes == 9586
    assert result.latest_1m_age_seconds == Decimal("60")
    assert result.readiness_code == "READY"
    assert result.latest_5m_close_timestamp_ms == NOW - 300_000
    assert result.latest_5m_age_seconds == Decimal("300")
    assert result.latest_15m_close_timestamp_ms == NOW - 900_000
    assert result.latest_15m_age_seconds == Decimal("900")


def test_readiness_blocks_insufficient_history():
    frames = complete_frames()
    frames["1min"] = frames["1min"][-5000:]
    result = SelectionDataReadiness().evaluate("btc_jpy", frames, now_ms=NOW)
    assert result.status == "insufficient_data"
    assert result.readiness_code == "PENDING_DATA"
    assert result.eligible_for_walk_forward is False
    assert any(reason.startswith("insufficient_1min_candles") for reason in result.blocking_reasons)


def test_readiness_blocks_candle_gaps_and_stale_latest_data():
    frames = complete_frames()
    frames["1min"][-1] = frames["1min"][-1].model_copy(
        update={"timestamp": frames["1min"][-1].timestamp + 5 * 60_000}
    )
    gapped = SelectionDataReadiness().evaluate("btc_jpy", frames, now_ms=NOW + 6 * 60_000)
    assert gapped.status == "gapped_data"
    assert gapped.readiness_code == "DATA_GAP"
    assert gapped.one_minute_gap_count == 1

    stale_frames = complete_frames(now_ms=NOW - 10 * 60_000)
    stale = SelectionDataReadiness().evaluate("btc_jpy", stale_frames, now_ms=NOW)
    assert stale.status == "stale_data"
    assert stale.readiness_code == "STALE_DATA"
    assert "latest_1min_candle_is_stale" in stale.blocking_reasons



def test_readiness_rejects_future_5m_and_15m_latest_candles():
    from sanny_crypto.backtest.engine import INTERVAL_MS

    for interval in ("5min", "15min"):
        frames = complete_frames()
        # Move the latest bar just beyond its expected close time, but keep
        # its spacing from the previous bar below the large-gap threshold.
        frames[interval][-1] = frames[interval][-1].model_copy(
            update={"timestamp": NOW - INTERVAL_MS[interval] + 1}
        )
        result = SelectionDataReadiness().evaluate("btc_jpy", frames, now_ms=NOW)
        assert result.status == "stale_data"
        assert result.readiness_code == "STALE_DATA"
        assert f"latest_{interval}_close_timestamp_is_in_the_future" in result.blocking_reasons


def test_readiness_requires_full_5m_and_15m_bar_counts():
    frames = complete_frames()
    frames["5min"] = frames["5min"][-1500:]
    frames["15min"] = frames["15min"][-500:]
    result = SelectionDataReadiness().evaluate("btc_jpy", frames, now_ms=NOW)
    assert result.status == "insufficient_data"
    assert any(reason.startswith("insufficient_5min_candles") for reason in result.blocking_reasons)
    assert any(reason.startswith("insufficient_15min_candles") for reason in result.blocking_reasons)


def test_readiness_rejects_timeframes_with_non_overlapping_history():
    frames = complete_frames()
    frames["15min"] = [
        item.model_copy(update={"timestamp": item.timestamp - 3 * 60 * 60 * 1000})
        for item in frames["15min"]
    ]
    result = SelectionDataReadiness().evaluate("btc_jpy", frames, now_ms=NOW)
    assert result.status == "insufficient_data"
    assert any(
        reason.startswith("insufficient_common_timeframe_overlap")
        for reason in result.blocking_reasons
    )


def test_readiness_blocks_invalid_ohlc_values():
    frames = complete_frames()
    frames["1min"][-1] = frames["1min"][-1].model_copy(
        update={"high": Decimal("99")}
    )
    result = SelectionDataReadiness().evaluate("btc_jpy", frames, now_ms=NOW)
    assert result.status == "gapped_data"
    assert "invalid_ohlc_1min_candles" in result.blocking_reasons


def complete_summary(pair="btc_jpy", now_ms=NOW):
    from sanny_crypto.backtest.engine import INTERVAL_MS

    summary = {}
    for interval, count in REQUIRED_COUNTS.items():
        duration = INTERVAL_MS[interval]
        last_timestamp = now_ms - 2 * duration
        first_timestamp = last_timestamp - (count - 1) * duration
        summary[interval] = {
            "candle_count": count,
            "first_ts": first_timestamp,
            "last_ts": last_timestamp,
            "invalid_or_unclosed_count": 0,
            "invalid_ohlc_count": 0,
            "gap_count": 0,
            "non_monotonic_count": 0,
        }
    return summary


def test_summary_readiness_matches_full_frame_readiness_for_complete_history():
    engine = SelectionDataReadiness()
    from_frames = engine.evaluate("btc_jpy", complete_frames(), now_ms=NOW)
    from_summary = engine.evaluate_summary(
        "btc_jpy", complete_summary(), now_ms=NOW,
    )

    assert from_summary.status == from_frames.status == "ready"
    assert from_summary.readiness_code == from_frames.readiness_code == "READY"
    assert from_summary.observed_1m_candles == from_frames.observed_1m_candles
    assert from_summary.observed_5m_candles == from_frames.observed_5m_candles
    assert from_summary.observed_15m_candles == from_frames.observed_15m_candles
    assert from_summary.latest_1m_age_seconds == from_frames.latest_1m_age_seconds
    assert from_summary.latest_5m_age_seconds == from_frames.latest_5m_age_seconds
    assert from_summary.latest_15m_age_seconds == from_frames.latest_15m_age_seconds
    assert from_summary.common_coverage_minutes == from_frames.common_coverage_minutes


def test_summary_readiness_preserves_missing_gap_ohlc_and_stale_blockers():
    engine = SelectionDataReadiness()

    missing = complete_summary()
    missing["1min"]["candle_count"] = 5000
    result = engine.evaluate_summary("btc_jpy", missing, now_ms=NOW)
    assert result.status == "insufficient_data"
    assert any(reason.startswith("insufficient_1min_candles") for reason in result.blocking_reasons)

    gapped = complete_summary()
    gapped["5min"]["gap_count"] = 2
    result = engine.evaluate_summary("btc_jpy", gapped, now_ms=NOW)
    assert result.status == "gapped_data"
    assert result.five_minute_gap_count == 2

    invalid = complete_summary()
    invalid["15min"]["invalid_ohlc_count"] = 1
    result = engine.evaluate_summary("btc_jpy", invalid, now_ms=NOW)
    assert result.status == "gapped_data"
    assert "invalid_ohlc_15min_candles" in result.blocking_reasons

    stale = complete_summary(now_ms=NOW - 10 * 60_000)
    result = engine.evaluate_summary("btc_jpy", stale, now_ms=NOW)
    assert result.status == "stale_data"
    assert result.blocking_reasons == ["latest_1min_candle_is_stale"]



def _summary_from_frames(frames):
    """Build the compact readiness shape from the same synthetic frame fixture."""
    from sanny_crypto.analysis.engine import TechnicalIndicatorEngine
    from sanny_crypto.backtest.engine import INTERVAL_MS

    summary = {}
    for interval, rows in frames.items():
        ordered = list(rows)
        gaps = sum(
            current.timestamp - previous.timestamp > INTERVAL_MS[interval] * 3
            for previous, current in zip(ordered, ordered[1:])
        )
        invalid_or_unclosed = sum(
            item.interval != interval or item.is_closed is not True
            for item in ordered
        )
        invalid_ohlc = 0
        if ordered:
            try:
                TechnicalIndicatorEngine._validate(ordered)
            except ValueError:
                invalid_ohlc = 1
        summary[interval] = {
            "candle_count": len(ordered),
            "first_ts": ordered[0].timestamp if ordered else None,
            "last_ts": ordered[-1].timestamp if ordered else None,
            "invalid_or_unclosed_count": invalid_or_unclosed,
            "invalid_ohlc_count": invalid_ohlc,
            "gap_count": gaps,
            "non_monotonic_count": sum(
                current.timestamp <= previous.timestamp
                for previous, current in zip(ordered, ordered[1:])
            ),
        }
    return summary


def test_summary_and_full_frame_readiness_match_across_acceptance_scenarios():
    scenarios = []

    missing = complete_frames()
    missing["1min"] = missing["1min"][-5000:]
    scenarios.append(("missing_1m", missing, NOW))

    gapped = complete_frames()
    gapped["5min"][-1] = gapped["5min"][-1].model_copy(
        update={"timestamp": gapped["5min"][-1].timestamp + 5 * 300_000}
    )
    scenarios.append(("gapped_5m", gapped, NOW + 6 * 300_000))

    invalid = complete_frames()
    invalid["15min"][-1] = invalid["15min"][-1].model_copy(
        update={"high": Decimal("98")}
    )
    scenarios.append(("invalid_ohlc_15m", invalid, NOW))

    stale = complete_frames(now_ms=NOW - 10 * 60_000)
    scenarios.append(("stale_latest_1m", stale, NOW))

    future = complete_frames()
    future["5min"][-1] = future["5min"][-1].model_copy(
        update={"timestamp": NOW - 300_000 + 1}
    )
    scenarios.append(("future_5m_close", future, NOW))

    non_overlapping = complete_frames()
    non_overlapping["15min"] = [
        item.model_copy(update={"timestamp": item.timestamp - 3 * 60 * 60 * 1000})
        for item in non_overlapping["15min"]
    ]
    scenarios.append(("timeframe_overlap", non_overlapping, NOW))

    engine = SelectionDataReadiness()
    for name, frames, now_ms in scenarios:
        frame_result = engine.evaluate("btc_jpy", frames, now_ms=now_ms)
        summary_result = engine.evaluate_summary(
            "btc_jpy", _summary_from_frames(frames), now_ms=now_ms,
        )
        assert summary_result.status == frame_result.status, name
        assert summary_result.readiness_code == frame_result.readiness_code, name
        assert summary_result.blocking_reasons == frame_result.blocking_reasons, name
        assert summary_result.eligible_for_walk_forward == frame_result.eligible_for_walk_forward, name



def test_readiness_common_overlap_exact_threshold_and_one_minute_below():
    engine = SelectionDataReadiness()

    exact = complete_frames()
    exact["15min"] = [
        item.model_copy(update={"timestamp": item.timestamp - 60_000})
        for item in exact["15min"]
    ]
    result = engine.evaluate("btc_jpy", exact, now_ms=NOW)
    assert result.common_coverage_minutes == 9585
    assert result.status == "ready"

    below = complete_frames()
    below["15min"] = [
        item.model_copy(update={"timestamp": item.timestamp - 120_000})
        for item in below["15min"]
    ]
    result = engine.evaluate("btc_jpy", below, now_ms=NOW)
    assert result.common_coverage_minutes == 9584
    assert result.status == "insufficient_data"
    assert any(
        reason.startswith("insufficient_common_timeframe_overlap")
        for reason in result.blocking_reasons
    )


def test_readiness_one_minute_freshness_exact_threshold_and_one_second_over():
    engine = SelectionDataReadiness()

    exact = complete_frames()
    exact["1min"] = [
        item.model_copy(update={"timestamp": item.timestamp - 240_000})
        for item in exact["1min"]
    ]
    result = engine.evaluate("btc_jpy", exact, now_ms=NOW)
    assert result.latest_1m_age_seconds == Decimal("300")
    assert result.status == "ready"

    stale = complete_frames()
    stale["1min"] = [
        item.model_copy(update={"timestamp": item.timestamp - 241_000})
        for item in stale["1min"]
    ]
    result = engine.evaluate("btc_jpy", stale, now_ms=NOW)
    assert result.latest_1m_age_seconds == Decimal("301")
    assert result.status == "stale_data"
    assert "latest_1min_candle_is_stale" in result.blocking_reasons
