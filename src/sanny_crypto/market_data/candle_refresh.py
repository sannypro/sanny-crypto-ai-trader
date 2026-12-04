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


class CandleClient(Protocol):
    async def get_candlesticks(
        self, pair: str, interval: CandleInterval, date: str | None = None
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

    current_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    cutoff_ms = current_ms - lookback_seconds * 1000
    normalized_pairs = sorted({pair.strip().lower() for pair in pairs if pair.strip()})
    if not normalized_pairs:
        raise ValueError("At least one market pair is required for candle refresh.")

    totals = {
        "requests": 0,
        "candles_received": 0,
        "candles_selected": 0,
        "accepted": 0,
        "duplicates": 0,
        "failures": 0,
    }

    for pair in normalized_pairs:
        for interval in REFRESH_INTERVALS:
            totals["requests"] += 1
            try:
                candles = await client.get_candlesticks(pair, interval)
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

    return totals


async def run_candle_refresh_worker(
    client: CandleClient,
    processor: CandleProcessor,
    pairs: Sequence[str],
    *,
    stop_event: asyncio.Event,
    interval_seconds: int = 60,
    lookback_seconds: int = 14_400,
) -> None:
    """Refresh recent candles immediately, then at a conservative fixed cadence."""
    if interval_seconds < 30:
        raise ValueError("Candle refresh interval must be at least 30 seconds.")

    while not stop_event.is_set():
        try:
            result = await refresh_recent_candles(
                client,
                processor,
                pairs,
                lookback_seconds=lookback_seconds,
            )
            LOGGER.info(
                "Recent candle refresh: requests=%d received=%d selected=%d "
                "accepted=%d duplicates=%d failures=%d",
                result["requests"],
                result["candles_received"],
                result["candles_selected"],
                result["accepted"],
                result["duplicates"],
                result["failures"],
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.error(
                "Recent candle refresh cycle failed: error_type=%s",
                type(exc).__name__,
            )

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except TimeoutError:
            pass
