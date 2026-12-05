"""Deterministic, bounded planning primitives for resumable Bitbank candle backfills.

This module deliberately does not start network work. The scheduler and persistent
checkpoint store are wired in a later step after the planner's date semantics are
covered by tests.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Literal

BackfillInterval = Literal["1min", "5min", "15min"]
BACKFILL_INTERVALS: tuple[BackfillInterval, ...] = ("1min", "5min", "15min")


@dataclass(frozen=True, slots=True)
class BackfillJob:
    pair: str
    interval: BackfillInterval
    utc_date: str


def utc_backfill_dates(
    *, start_date: date, end_date: date
) -> tuple[str, ...]:
    """Return inclusive UTC calendar dates in oldest-first YYYYMMDD order."""
    if end_date < start_date:
        raise ValueError("Backfill end date cannot be earlier than start date.")
    days = (end_date - start_date).days
    return tuple(
        (start_date + timedelta(days=offset)).strftime("%Y%m%d")
        for offset in range(days + 1)
    )


def build_backfill_batch(
    pairs: list[str],
    *,
    start_date: date,
    end_date: date,
    max_requests: int,
    intervals: tuple[BackfillInterval, ...] = BACKFILL_INTERVALS,
    completed: set[tuple[str, str, str]] | None = None,
) -> tuple[BackfillJob, ...]:
    """Build a deterministic oldest-first request batch, capped by max_requests.

    A completed key is (pair, interval, YYYYMMDD). Failed jobs are intentionally
    absent from completed and therefore remain eligible for retry next batch.
    """
    if max_requests < 1:
        raise ValueError("max_requests must be at least one.")
    if not intervals or any(item not in BACKFILL_INTERVALS for item in intervals):
        raise ValueError("Only 1min, 5min, and 15min backfill intervals are supported.")
    normalized_pairs = sorted({pair.strip().lower() for pair in pairs if pair.strip()})
    if not normalized_pairs:
        raise ValueError("At least one market pair is required.")
    done = completed or set()
    dates = utc_backfill_dates(start_date=start_date, end_date=end_date)
    jobs: list[BackfillJob] = []
    for utc_date in dates:
        for pair in normalized_pairs:
            for interval in intervals:
                key = (pair, interval, utc_date)
                if key in done:
                    continue
                jobs.append(BackfillJob(pair=pair, interval=interval, utc_date=utc_date))
                if len(jobs) >= max_requests:
                    return tuple(jobs)
    return tuple(jobs)


def default_backfill_start_date(*, now: datetime, history_days: int = 7) -> date:
    """Return the first UTC date in a window ending yesterday (complete days only)."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware.")
    if not 1 <= history_days <= 30:
        raise ValueError("history_days must be between 1 and 30.")
    today_utc = now.astimezone(timezone.utc).date()
    return today_utc - timedelta(days=history_days)
