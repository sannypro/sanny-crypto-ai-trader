from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from sanny_crypto.exchange.bitbank.client import BitbankAPIError
from sanny_crypto.exchange.bitbank.models import Candle
from sanny_crypto.market_data.backfill import HistoricalCandleBackfill


class FakeClient:
    def __init__(self, fail_on=None, empty_on=None):
        self.calls = []
        self.fail_on = fail_on
        self.empty_on = empty_on

    async def get_candlesticks(self, pair, interval, *, date):
        self.calls.append((pair, interval, date))
        if self.fail_on == (interval, date):
            raise BitbankAPIError("historical candles temporarily unavailable", status_code=404)
        if self.empty_on == (interval, date):
            return []
        local_midday = datetime.strptime(date, "%Y%m%d").replace(
            hour=12, tzinfo=ZoneInfo("Asia/Tokyo")
        )
        return [Candle(
            pair=pair, interval=interval,
            open=Decimal("100"), high=Decimal("101"),
            low=Decimal("99"), close=Decimal("100.5"),
            volume=Decimal("1000"),
            timestamp=int(local_midday.timestamp() * 1000),
        )]


class FakeProcessor:
    async def ingest_candles(self, candles, *, source):
        assert source == "rest_historical"
        from sanny_crypto.market_data.models import IngestSummary
        return IngestSummary(accepted=len(candles))


@pytest.mark.asyncio
async def test_backfill_fetches_three_required_intervals_per_day_and_ingests():
    client = FakeClient()
    service = HistoricalCandleBackfill(
        client, FakeProcessor(), request_spacing_seconds=0,
    )
    result = await service.run(
        "BTC_JPY", start_date="20261201", end_date="20261202",
        today=date(2026, 12, 4),
    )
    assert result.status == "completed"
    assert result.requests_attempted == 6
    assert result.candles_received == 6
    assert result.accepted == 6
    assert len(client.calls) == 6
    assert {call[1] for call in client.calls} == {"1min", "5min", "15min"}


@pytest.mark.asyncio
async def test_backfill_reports_partial_failures_and_empty_responses():
    client = FakeClient(
        fail_on=("5min", "20261201"),
        empty_on=("15min", "20261202"),
    )
    service = HistoricalCandleBackfill(
        client, FakeProcessor(), request_spacing_seconds=0,
    )
    result = await service.run(
        "btc_jpy", start_date="20261201", end_date="20261202",
        today=date(2026, 12, 4),
    )
    assert result.status == "partial"
    assert result.candles_received == 4
    assert result.accepted == 4
    assert result.empty_responses == 1
    assert len(result.failures) == 1
    assert result.failures[0].interval == "5min"


@pytest.mark.asyncio
async def test_backfill_rejects_future_invalid_and_overlong_ranges():
    service = HistoricalCandleBackfill(
        FakeClient(), FakeProcessor(), request_spacing_seconds=0,
    )
    with pytest.raises(ValueError, match="YYYYMMDD"):
        await service.run(
            "btc_jpy", start_date="2026-12-01", end_date="20261202",
            today=date(2026, 12, 4),
        )
    with pytest.raises(ValueError, match="future"):
        await service.run(
            "btc_jpy", start_date="20261204", end_date="20261205",
            today=date(2026, 12, 4),
        )
    with pytest.raises(ValueError, match="14 calendar days"):
        await service.run(
            "btc_jpy", start_date="20261101", end_date="20261115",
            today=date(2026, 12, 4),
        )



@pytest.mark.asyncio
async def test_backfill_marks_quality_rejected_candles_as_partial():
    from sanny_crypto.market_data.models import IngestSummary

    class RejectingProcessor:
        async def ingest_candles(self, candles, *, source):
            return IngestSummary(future_timestamp=len(candles))

    service = HistoricalCandleBackfill(
        FakeClient(), RejectingProcessor(), request_spacing_seconds=0,
    )
    result = await service.run(
        "btc_jpy", start_date="20261201", end_date="20261201",
        today=date(2026, 12, 4),
    )
    assert result.candles_received == 3
    assert result.accepted == 0
    assert result.future_timestamp == 3
    assert result.status == "partial"
