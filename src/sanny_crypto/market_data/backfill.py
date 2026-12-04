"""Rate-limited, bounded Bitbank historical-candle backfill."""
import asyncio
import json
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel

from sanny_crypto.exchange.bitbank.client import BitbankAPIError, normalize_pair
from sanny_crypto.exchange.bitbank.models import Candle, CandleInterval
from sanny_crypto.market_data.models import IngestSummary
from sanny_crypto.market_data.processor import MarketDataProcessor

BACKFILL_INTERVALS: tuple[CandleInterval, ...] = ("1min", "5min", "15min")
MAX_BACKFILL_DAYS = 14


class BackfillFailure(BaseModel):
    date: str
    interval: str
    error_type: str
    message: str


class HistoricalBackfillResponse(BaseModel):
    pair: str
    status: Literal["completed", "partial", "failed"]
    start_date: str
    end_date: str
    days_requested: int
    intervals: list[str]
    requests_attempted: int
    candles_received: int
    accepted: int
    duplicates: int
    stale: int
    out_of_order: int
    future_timestamp: int
    empty_responses: int
    failures: list[BackfillFailure]
    note: str = (
        "Public historical market data only. Repeated runs are safe because event IDs are deduplicated. "
        "The selector still checks actual closed-candle coverage and may return insufficient_data."
    )


class HistoricalCandleBackfill:
    """Fetch each date/timeframe serially below Bitbank's normal public QUERY rate limit."""

    def __init__(
        self,
        client,
        processor: MarketDataProcessor,
        *,
        timezone_name: str = "Asia/Tokyo",
        request_spacing_seconds: float = 0.15,
    ) -> None:
        if not 0 <= request_spacing_seconds <= 5:
            raise ValueError("Request spacing must be between 0 and 5 seconds.")
        self.client = client
        self.processor = processor
        self.timezone_name = timezone_name
        self.request_spacing_seconds = request_spacing_seconds

    @staticmethod
    def _parse_date(value: str, field_name: str) -> date:
        try:
            return datetime.strptime(value, "%Y%m%d").date()
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{field_name} must use YYYYMMDD format.") from exc

    async def run(
        self,
        pair: str,
        *,
        start_date: str,
        end_date: str,
        today: date | None = None,
    ) -> HistoricalBackfillResponse:
        normalized_pair = normalize_pair(pair)
        start = self._parse_date(start_date, "start_date")
        end = self._parse_date(end_date, "end_date")
        local_today = today or datetime.now(ZoneInfo(self.timezone_name)).date()
        if start > end:
            raise ValueError("start_date must be on or before end_date.")
        if end > local_today:
            raise ValueError("end_date cannot be in the future.")
        days = (end - start).days + 1
        if days > MAX_BACKFILL_DAYS:
            raise ValueError(f"Backfill is limited to {MAX_BACKFILL_DAYS} calendar days per request.")

        totals = IngestSummary()
        candles_received = requests_attempted = empty_responses = 0
        failures: list[BackfillFailure] = []
        for day_offset in range(days):
            day = start + timedelta(days=day_offset)
            date_text = day.strftime("%Y%m%d")
            for interval in BACKFILL_INTERVALS:
                if requests_attempted:
                    await asyncio.sleep(self.request_spacing_seconds)
                requests_attempted += 1
                try:
                    candles: list[Candle] = await self.client.get_candlesticks(
                        normalized_pair, interval, date=date_text,
                    )
                    candles_received += len(candles)
                    if not candles:
                        empty_responses += 1
                        continue
                    summary = await self.processor.ingest_candles(
                        candles, source="rest_historical",
                    )
                    totals.accepted += summary.accepted
                    totals.duplicates += summary.duplicates
                    totals.stale += summary.stale
                    totals.out_of_order += summary.out_of_order
                    totals.future_timestamp += summary.future_timestamp
                except (BitbankAPIError, ValueError) as exc:
                    failures.append(BackfillFailure(
                        date=date_text,
                        interval=interval,
                        error_type=type(exc).__name__,
                        message=str(exc)[:240],
                    ))
            print(json.dumps({
                "event": "historical_backfill_day_completed",
                "pair": normalized_pair,
                "date": date_text,
                "requests_attempted": requests_attempted,
                "candles_received": candles_received,
                "accepted": totals.accepted,
                "duplicates": totals.duplicates,
                "failures": len(failures),
            }), flush=True)

        quality_rejections = totals.stale + totals.out_of_order + totals.future_timestamp
        if (
            not failures and empty_responses == 0
            and quality_rejections == 0 and candles_received > 0
        ):
            status = "completed"
        elif candles_received > 0:
            status = "partial"
        else:
            status = "failed"
        return HistoricalBackfillResponse(
            pair=normalized_pair,
            status=status,
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            days_requested=days,
            intervals=list(BACKFILL_INTERVALS),
            requests_attempted=requests_attempted,
            candles_received=candles_received,
            accepted=totals.accepted,
            duplicates=totals.duplicates,
            stale=totals.stale,
            out_of_order=totals.out_of_order,
            future_timestamp=totals.future_timestamp,
            empty_responses=empty_responses,
            failures=failures,
        )
