from datetime import date, datetime, timezone

import pytest

from sanny_crypto.market_data.backfill_planner import (
    build_backfill_batch,
    default_backfill_start_date,
    utc_backfill_dates,
)


def test_utc_backfill_dates_are_inclusive_and_oldest_first():
    assert utc_backfill_dates(
        start_date=date(2026, 12, 1), end_date=date(2026, 12, 3)
    ) == ("20261201", "20261202", "20261203")


def test_batch_is_bounded_and_deterministic():
    jobs = build_backfill_batch(
        ["ETH_JPY", "btc_jpy", "BTC_JPY"],
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 2),
        max_requests=4,
    )
    assert [(job.pair, job.interval, job.utc_date) for job in jobs] == [
        ("btc_jpy", "1min", "20261201"),
        ("btc_jpy", "5min", "20261201"),
        ("btc_jpy", "15min", "20261201"),
        ("eth_jpy", "1min", "20261201"),
    ]


def test_completed_jobs_are_skipped_so_failed_jobs_can_be_retried():
    completed = {("btc_jpy", "1min", "20261201")}
    jobs = build_backfill_batch(
        ["btc_jpy"],
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 1),
        max_requests=3,
        completed=completed,
    )
    assert [job.interval for job in jobs] == ["5min", "15min"]


def test_rejects_invalid_limits_ranges_and_pairs():
    with pytest.raises(ValueError, match="at least one"):
        build_backfill_batch(
            [], start_date=date(2026, 12, 1), end_date=date(2026, 12, 1),
            max_requests=1,
        )
    with pytest.raises(ValueError, match="at least one"):
        build_backfill_batch(
            ["btc_jpy"], start_date=date(2026, 12, 1), end_date=date(2026, 12, 1),
            max_requests=0,
        )
    with pytest.raises(ValueError, match="earlier"):
        utc_backfill_dates(
            start_date=date(2026, 12, 2), end_date=date(2026, 12, 1)
        )


def test_default_start_uses_complete_utc_days_and_requires_aware_time():
    now = datetime(2026, 12, 5, 1, 30, tzinfo=timezone.utc)
    assert default_backfill_start_date(now=now, history_days=7) == date(2026, 11, 28)
    with pytest.raises(ValueError, match="timezone-aware"):
        default_backfill_start_date(now=datetime(2026, 12, 5))
