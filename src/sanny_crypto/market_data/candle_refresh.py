"""Bounded REST refresh of recent closed Bitbank candles."""

import asyncio
import logging
import time
from collections.abc import Sequence
from typing import Protocol

from sanny_crypto.exchange.bitbank.models import Candle, CandleInterval


LOGGER = logging.getLogger("uvicorn.error")
INTERVAL_MS: dict[str, int] = {
    "1min": 60_000,
    "5min": 300_000,
    "15min": 900_000,
}
REFRESH_INTERVALS: tuple[CandleInterval, ...] = ("1min", "5min", "15min")
FAST_REFRESH_INTERVALS: tuple[CandleInterval, ...] = ("1min",)
SLOW_REFRESH_INTERVALS: tuple[CandleInterval, ...] = ("5min", "15min")
# 1m freshness is the strict five-minute selection gate. The larger 5m/15m
# REST batch is slower, so run it every ten minutes instead of blocking the
# next 1m refresh after every five-minute boundary.
SLOW_REFRESH_INTERVAL_SECONDS = 600
CANDLE_INGEST_BATCH_PAIR_SIZE = 4


class CandleClient(Protocol):
    async def get_candlesticks(
        self, pair: str, interval: CandleInterval, date: str | None = None,
        *, lookback_seconds: int = 14_400, priority: bool = False,
    ) -> list[Candle]: ...


class CandleProcessor(Protocol):
    async def ingest_candles(
        self, candles: list[Candle], *, source: str = "rest_historical"
    ): ...


async def refresh_recent_candles(
    client: CandleClient,
    processor: CandleProcessor,
    pairs: Sequence[str],
    *,
    lookback_seconds: int = 14_400,
    request_spacing_seconds: float = 0.15,
    now_ms: int | None = None,
    priority_pairs: Sequence[str] = (),
    pair_concurrency: int = 4,
    intervals: Sequence[CandleInterval] = REFRESH_INTERVALS,
) -> dict[str, int]:
    """Fetch each configured pair/timeframe, ingesting only recent, fully closed bars.

    Bitbank's public candlestick endpoint returns the current local day's history.
    Filtering before ingestion keeps database work bounded while backfilling short
    gaps that would otherwise make walk-forward data readiness fail closed.
    """
    if lookback_seconds < 3_600:
        raise ValueError("Candle refresh lookback must be at least one hour.")
    if request_spacing_seconds < 0:
        raise ValueError("Request spacing cannot be negative.")
    selected_intervals = tuple(dict.fromkeys(intervals))
    if not selected_intervals or any(interval not in INTERVAL_MS for interval in selected_intervals):
        raise ValueError("Candle refresh intervals must contain supported intervals.")
    if not 1 <= pair_concurrency <= 8:
        raise ValueError("Candle refresh pair concurrency must be between one and eight.")

    current_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    cutoff_ms = current_ms - lookback_seconds * 1000
    pair_set = {pair.strip().lower() for pair in pairs if pair.strip()}
    if not pair_set:
        raise ValueError("At least one market pair is required for candle refresh.")
    prioritized = list(dict.fromkeys(
        pair.strip().lower() for pair in priority_pairs
        if pair.strip() and pair.strip().lower() in pair_set
    ))
    normalized_pairs = prioritized + sorted(pair_set.difference(prioritized))

    cycle_started = time.monotonic()
    completed_pairs = 0
    progress_interval = max(1, min(10, len(normalized_pairs)))
    next_progress = progress_interval
    LOGGER.info(
        "Recent candle refresh started: pairs=%d intervals=%d requests_planned=%d "
        "lookback_seconds=%d pair_concurrency=%d ingest_batch_pairs=%d",
        len(normalized_pairs), len(selected_intervals),
        len(normalized_pairs) * len(selected_intervals),
        lookback_seconds, pair_concurrency, CANDLE_INGEST_BATCH_PAIR_SIZE,
    )

    totals = {
        "requests": 0,
        "candles_received": 0,
        "candles_selected": 0,
        "accepted": 0,
        "duplicates": 0,
        "failures": 0,
        "ingest_batches": 0,
        "ingest_failures": 0,
    }
    request_durations_ms: list[float] = []
    ingest_durations_ms: list[float] = []
    lock_wait_durations_ms: list[float] = []
    persist_durations_ms: list[float] = []

    async def fetch_pair(pair: str) -> list[Candle]:
        recent_closed: list[Candle] = []
        for interval in selected_intervals:
            totals["requests"] += 1
            try:
                request_started = time.monotonic()
                try:
                    candles = await client.get_candlesticks(
                        pair,
                        interval,
                        lookback_seconds=lookback_seconds,
                        priority=interval == "1min",
                    )
                finally:
                    request_durations_ms.append(
                        (time.monotonic() - request_started) * 1000
                    )
                totals["candles_received"] += len(candles)
                duration_ms = INTERVAL_MS[interval]
                selected = [
                    candle
                    for candle in candles
                    if candle.timestamp >= cutoff_ms
                    and candle.timestamp + duration_ms <= current_ms
                ]
                totals["candles_selected"] += len(selected)
                recent_closed.extend(selected)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                totals["failures"] += 1
                status_code = getattr(exc, "status_code", None)
                api_code = getattr(exc, "api_code", None)
                message = " ".join(str(exc).split())[:240]
                LOGGER.warning(
                    "Recent candle refresh failed: pair=%s interval=%s error_type=%s "
                    "http_status=%s api_code=%s detail=%s",
                    pair,
                    interval,
                    type(exc).__name__,
                    status_code,
                    api_code,
                    message,
                )
            if request_spacing_seconds:
                await asyncio.sleep(request_spacing_seconds)
        return recent_closed

    pair_semaphore = asyncio.Semaphore(pair_concurrency)

    async def bounded_fetch(pair: str) -> list[Candle]:
        async with pair_semaphore:
            return await fetch_pair(pair)

    # Fetch a bounded group of pairs, then persist one combined candle batch.
    # This cuts single-writer lock acquisitions and database transactions while
    # keeping memory bounded and preserving per-pair/timeframe fetch failures.
    for batch_start in range(0, len(normalized_pairs), CANDLE_INGEST_BATCH_PAIR_SIZE):
        pair_batch = normalized_pairs[
            batch_start : batch_start + CANDLE_INGEST_BATCH_PAIR_SIZE
        ]
        pair_candles = await asyncio.gather(
            *(bounded_fetch(pair) for pair in pair_batch)
        )
        batch_candles = [
            candle for candles in pair_candles for candle in candles
        ]
        if batch_candles:
            totals["ingest_batches"] += 1
            ingest_started = time.monotonic()
            try:
                result = await processor.ingest_candles(
                    batch_candles, source="rest_historical"
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                ingest_durations_ms.append(
                    (time.monotonic() - ingest_started) * 1000
                )
                failed_pairs = sum(bool(candles) for candles in pair_candles)
                totals["ingest_failures"] += failed_pairs
                totals["failures"] += failed_pairs
                message = " ".join(str(exc).split())[:240]
                LOGGER.warning(
                    "Recent candle batch ingest failed: pairs=%s candles=%d "
                    "error_type=%s detail=%s",
                    ",".join(pair_batch),
                    len(batch_candles),
                    type(exc).__name__,
                    message,
                )
            else:
                ingest_durations_ms.append(
                    (time.monotonic() - ingest_started) * 1000
                )
                lock_wait_durations_ms.append(
                    float(getattr(result, "write_lock_wait_ms", 0))
                )
                persist_durations_ms.append(
                    float(getattr(result, "repository_write_ms", 0))
                )
                totals["accepted"] += int(result.accepted)
                totals["duplicates"] += int(result.duplicates)

        completed_pairs += len(pair_batch)
        if completed_pairs >= next_progress or completed_pairs == len(normalized_pairs):
            LOGGER.info(
                "Recent candle refresh progress: pairs_completed=%d pairs_total=%d "
                "requests=%d ingest_batches=%d failures=%d elapsed_seconds=%.1f",
                completed_pairs,
                len(normalized_pairs),
                totals["requests"],
                totals["ingest_batches"],
                totals["failures"],
                time.monotonic() - cycle_started,
            )
            next_progress = completed_pairs + progress_interval

    for metric_name, durations in (
        ("request", request_durations_ms),
        ("ingest", ingest_durations_ms),
        ("lock_wait", lock_wait_durations_ms),
        ("persist", persist_durations_ms),
    ):
        if durations:
            ordered_durations = sorted(durations)
            totals[f"{metric_name}_ms_avg"] = round(
                sum(ordered_durations) / len(ordered_durations)
            )
            p95_index = max(
                0,
                min(
                    len(ordered_durations) - 1,
                    int(len(ordered_durations) * 0.95 + 0.999999) - 1,
                ),
            )
            totals[f"{metric_name}_ms_p95"] = round(ordered_durations[p95_index])
            totals[f"{metric_name}_ms_max"] = round(ordered_durations[-1])
        else:
            totals[f"{metric_name}_ms_avg"] = 0
            totals[f"{metric_name}_ms_p95"] = 0
            totals[f"{metric_name}_ms_max"] = 0
    return totals


async def run_candle_refresh_worker(
    client: CandleClient,
    processor: CandleProcessor,
    pairs: Sequence[str],
    *,
    stop_event: asyncio.Event,
    interval_seconds: int = 60,
    lookback_seconds: int = 14_400,
    priority_pairs: Sequence[str] = (),
    pair_concurrency: int = 4,
) -> None:
    """Refresh fast and slow candle intervals independently.

    The 1m selector freshness gate is strict. A full-universe 5m/15m refresh
    can take several minutes, so it must not block subsequent 1m refreshes.
    Both loops share the public client's request limiter and bounded pair
    concurrency, keeping combined REST traffic controlled.
    """
    if interval_seconds < 30:
        raise ValueError("Candle refresh interval must be at least 30 seconds.")

    async def refresh_loop(intervals: Sequence[CandleInterval], cadence_seconds: int) -> None:
        while not stop_event.is_set():
            phase_started = time.monotonic()
            try:
                result = await refresh_recent_candles(
                    client,
                    processor,
                    pairs,
                    lookback_seconds=lookback_seconds,
                    priority_pairs=priority_pairs,
                    pair_concurrency=pair_concurrency,
                    intervals=intervals,
                )
                LOGGER.info(
                    "Recent candle refresh phase: intervals=%s requests=%d received=%d "
                    "selected=%d accepted=%d duplicates=%d failures=%d "
                    "ingest_batches=%d ingest_failures=%d duration_seconds=%.1f "
                    "request_ms_avg=%d request_ms_p95=%d request_ms_max=%d "
                    "ingest_ms_avg=%d ingest_ms_p95=%d ingest_ms_max=%d "
                    "lock_wait_ms_avg=%d lock_wait_ms_p95=%d lock_wait_ms_max=%d "
                    "persist_ms_avg=%d persist_ms_p95=%d persist_ms_max=%d",
                    ",".join(intervals),
                    result["requests"],
                    result["candles_received"],
                    result["candles_selected"],
                    result["accepted"],
                    result["duplicates"],
                    result["failures"],
                    result.get("ingest_batches", 0),
                    result.get("ingest_failures", 0),
                    time.monotonic() - phase_started,
                    result.get("request_ms_avg", 0),
                    result.get("request_ms_p95", 0),
                    result.get("request_ms_max", 0),
                    result.get("ingest_ms_avg", 0),
                    result.get("ingest_ms_p95", 0),
                    result.get("ingest_ms_max", 0),
                    result.get("lock_wait_ms_avg", 0),
                    result.get("lock_wait_ms_p95", 0),
                    result.get("lock_wait_ms_max", 0),
                    result.get("persist_ms_avg", 0),
                    result.get("persist_ms_p95", 0),
                    result.get("persist_ms_max", 0),
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.error(
                    "Recent candle refresh phase failed: intervals=%s error_type=%s duration_seconds=%.1f",
                    ",".join(intervals), type(exc).__name__, time.monotonic() - phase_started,
                )

            if stop_event.is_set():
                break

            # Cadence is measured start-to-start, not as an extra sleep after the
            # cycle finishes. A full-universe 1m refresh can take longer than its
            # configured 60-second cadence; adding another 60-second delay would
            # push the effective per-pair refresh interval beyond the 5-minute
            # freshness gate. Never overlap cycles: an overrun simply starts the
            # next pass immediately after this one completes.
            elapsed_seconds = max(0.0, time.monotonic() - phase_started)
            wait_seconds = max(0.0, cadence_seconds - elapsed_seconds)
            LOGGER.info(
                "Recent candle refresh cadence: intervals=%s duration_seconds=%.1f "
                "configured_seconds=%d next_delay_seconds=%.1f",
                ",".join(intervals),
                elapsed_seconds,
                cadence_seconds,
                wait_seconds,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=wait_seconds)
            except TimeoutError:
                pass

    await asyncio.gather(
        refresh_loop(FAST_REFRESH_INTERVALS, interval_seconds),
        refresh_loop(SLOW_REFRESH_INTERVALS, SLOW_REFRESH_INTERVAL_SECONDS),
    )
