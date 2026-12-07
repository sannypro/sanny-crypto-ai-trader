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


class CandleClient(Protocol):
    async def get_candlesticks(
        self, pair: str, interval: CandleInterval, date: str | None = None,
        *, lookback_seconds: int = 14_400,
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
    LOGGER.info(
        "Recent candle refresh started: pairs=%d intervals=%d requests_planned=%d "
        "lookback_seconds=%d pair_concurrency=%d",
        len(normalized_pairs), len(selected_intervals),
        len(normalized_pairs) * len(selected_intervals),
        lookback_seconds, pair_concurrency,
    )

    totals = {
        "requests": 0,
        "candles_received": 0,
        "candles_selected": 0,
        "accepted": 0,
        "duplicates": 0,
        "failures": 0,
    }

    async def refresh_pair(pair: str) -> None:
        nonlocal completed_pairs
        for interval in selected_intervals:
            totals["requests"] += 1
            try:
                candles = await client.get_candlesticks(
                    pair, interval, lookback_seconds=lookback_seconds
                )
                totals["candles_received"] += len(candles)
                duration_ms = INTERVAL_MS[interval]
                recent_closed = [
                    candle
                    for candle in candles
                    if candle.timestamp >= cutoff_ms
                    and candle.timestamp + duration_ms <= current_ms
                ]
                totals["candles_selected"] += len(recent_closed)
                if recent_closed:
                    result = await processor.ingest_candles(
                        recent_closed, source="rest_historical"
                    )
                    totals["accepted"] += int(result.accepted)
                    totals["duplicates"] += int(result.duplicates)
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
        completed_pairs += 1
        if completed_pairs % progress_interval == 0 or completed_pairs == len(normalized_pairs):
            LOGGER.info(
                "Recent candle refresh progress: pairs_completed=%d pairs_total=%d "
                "requests=%d failures=%d elapsed_seconds=%.1f",
                completed_pairs, len(normalized_pairs), totals["requests"],
                totals["failures"], time.monotonic() - cycle_started,
            )

    pair_semaphore = asyncio.Semaphore(pair_concurrency)

    async def bounded_refresh(pair: str) -> None:
        async with pair_semaphore:
            await refresh_pair(pair)

    # The public client applies one shared request-start limiter across these
    # tasks, so bounded parallelism does not create REST request bursts.
    await asyncio.gather(*(bounded_refresh(pair) for pair in normalized_pairs))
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
    """Refresh 1m candles every cycle and 5m/15m candles every ten minutes."""
    if interval_seconds < 30:
        raise ValueError("Candle refresh interval must be at least 30 seconds.")

    next_slow_refresh = 0.0
    while not stop_event.is_set():
        cycle_started = time.monotonic()
        refresh_sets = []
        if time.monotonic() >= next_slow_refresh:
            # The slow 5m/15m REST batch can take several minutes across the
            # full pair universe. Run it before 1m so it cannot age the strict
            # five-minute entry-freshness gate immediately after the refresh.
            refresh_sets.append(SLOW_REFRESH_INTERVALS)
            next_slow_refresh = time.monotonic() + SLOW_REFRESH_INTERVAL_SECONDS
        refresh_sets.append(FAST_REFRESH_INTERVALS)

        for intervals in refresh_sets:
            if stop_event.is_set():
                break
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
                    "selected=%d accepted=%d duplicates=%d failures=%d duration_seconds=%.1f",
                    ",".join(intervals),
                    result["requests"],
                    result["candles_received"],
                    result["candles_selected"],
                    result["accepted"],
                    result["duplicates"],
                    result["failures"],
                    time.monotonic() - phase_started,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.error(
                    "Recent candle refresh phase failed: intervals=%s error_type=%s duration_seconds=%.1f",
                    ",".join(intervals), type(exc).__name__, time.monotonic() - phase_started,
                )

        LOGGER.info(
            "Recent candle refresh cycle finished: duration_seconds=%.1f next_slow_refresh_in_seconds=%.1f",
            time.monotonic() - cycle_started,
            max(0.0, next_slow_refresh - time.monotonic()),
        )
        if stop_event.is_set():
            break
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except TimeoutError:
            pass
