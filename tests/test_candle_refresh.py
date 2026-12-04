from decimal import Decimal

import pytest

from sanny_crypto.exchange.bitbank.models import Candle
from sanny_crypto.market_data.candle_refresh import refresh_recent_candles
from sanny_crypto.market_data.models import IngestSummary


class FakeCandleClient:
    def __init__(self, now_ms: int, *, fail_on: tuple[str, str] | None = None):
        self.now_ms = now_ms
        self.fail_on = fail_on
        self.calls: list[tuple[str, str]] = []

    async def get_candlesticks(self, pair, interval, date=None):
        self.calls.append((pair, interval))
        if self.fail_on == (pair, interval):
            raise RuntimeError("temporary provider failure")
        duration_ms = {"1min": 60_000, "5min": 300_000, "15min": 900_000}[interval]
        bucket = (self.now_ms // duration_ms) * duration_ms
        return [
            Candle(
                pair=pair,
                interval=interval,
                open=Decimal("100"),
                high=Decimal("101"),
                low=Decimal("99"),
                close=Decimal("100.5"),
                volume=Decimal("10"),
                timestamp=self.now_ms - 8 * 60 * 60 * 1000,
            ),
            Candle(
                pair=pair,
                interval=interval,
                open=Decimal("100"),
                high=Decimal("101"),
                low=Decimal("99"),
                close=Decimal("100.5"),
                volume=Decimal("10"),
                timestamp=bucket - duration_ms,
            ),
            Candle(
                pair=pair,
                interval=interval,
                open=Decimal("100"),
                high=Decimal("101"),
                low=Decimal("99"),
                close=Decimal("100.5"),
                volume=Decimal("10"),
                timestamp=bucket,
            ),
        ]


class FakeCandleProcessor:
    def __init__(self):
        self.calls: list[tuple[str, list[Candle]]] = []

    async def ingest_candles(self, candles, *, source="rest_historical"):
        self.calls.append((source, candles))
        return IngestSummary(accepted=len(candles))


@pytest.mark.asyncio
async def test_refresh_ingests_only_recent_fully_closed_candles():
    now_ms = 1_800_000_000_000
    client = FakeCandleClient(now_ms)
    processor = FakeCandleProcessor()

    result = await refresh_recent_candles(
        client,
        processor,
        ["BTC_JPY"],
        lookback_seconds=4 * 60 * 60,
        request_spacing_seconds=0,
        now_ms=now_ms,
    )

    assert result["requests"] == 3
    assert result["failures"] == 0
    assert result["candles_selected"] == 3
    assert result["accepted"] == 3
    assert [call[1] for call in client.calls] == ["1min", "5min", "15min"]
    assert all(source == "rest_historical" for source, _ in processor.calls)
    assert all(len(candles) == 1 for _, candles in processor.calls)


@pytest.mark.asyncio
async def test_refresh_continues_after_a_pair_timeframe_provider_error():
    now_ms = 1_800_000_000_000
    client = FakeCandleClient(now_ms, fail_on=("btc_jpy", "5min"))
    processor = FakeCandleProcessor()

    result = await refresh_recent_candles(
        client,
        processor,
        ["btc_jpy", "eth_jpy"],
        request_spacing_seconds=0,
        now_ms=now_ms,
    )

    assert result["requests"] == 6
    assert result["failures"] == 1
    assert len(processor.calls) == 5


@pytest.mark.asyncio
async def test_refresh_rejects_empty_pairs_and_too_short_lookback():
    client = FakeCandleClient(1_800_000_000_000)
    processor = FakeCandleProcessor()

    with pytest.raises(ValueError, match="At least one market pair"):
        await refresh_recent_candles(
            client, processor, [], request_spacing_seconds=0
        )
    with pytest.raises(ValueError, match="at least one hour"):
        await refresh_recent_candles(
            client,
            processor,
            ["btc_jpy"],
            lookback_seconds=3599,
            request_spacing_seconds=0,
        )
