from datetime import datetime
from decimal import Decimal

import pytest

from sanny_crypto.backtest.service import BacktestService
from sanny_crypto.market_data.models import NormalizedMarketEvent


class FakeCandleRepository:
    def __init__(self, events):
        self.events = events
        self.requested_limit = None

    async def list_candle_events(self, *, pair, limit=12000):
        self.requested_limit = limit
        return self.events

    async def list_events(self, *, limit=100, pair=None, event_type=None):
        return self.events[:limit]


def event(pair, interval, timestamp, received, *, source="rest_historical", closed=False):
    return NormalizedMarketEvent(
        event_id=f"{timestamp:064x}",
        exchange="bitbank",
        pair=pair,
        event_type="candle",
        source=source,
        event_timestamp_ms=timestamp,
        received_at_ms=received,
        payload={
            "pair": pair, "interval": interval,
            "open": "100", "high": "101", "low": "99", "close": "100.5",
            "volume": "1000", "timestamp": timestamp,
            **({"is_closed": True} if closed else {}),
        },
    )


@pytest.mark.asyncio
async def test_load_frames_loads_closed_historical_candles_without_recursive_call():
    base = 1_800_000_000_000
    events = []
    for interval, duration in (("1min", 60_000), ("5min", 300_000), ("15min", 900_000)):
        for index in range(65):
            timestamp = base + index * duration
            events.append(event("btc_jpy", interval, timestamp, timestamp + 1))
    repo = FakeCandleRepository(events)
    service = BacktestService(repo, engine=None)

    frames = await service.load_frames("BTC_JPY", limit=100, now_ms=base + 70 * 900_000)

    assert repo.requested_limit == 300
    assert len(frames["1min"]) == 65
    assert len(frames["5min"]) == 65
    assert len(frames["15min"]) == 65
    assert all(candle.is_closed is True for candles in frames.values() for candle in candles)


@pytest.mark.asyncio
async def test_load_frames_chooses_latest_received_revision_for_same_candle():
    base = 1_800_000_000_000
    original = event("btc_jpy", "1min", base, base + 1)
    revised = event("btc_jpy", "1min", base, base + 2)
    repo = FakeCandleRepository([original, revised])
    service = BacktestService(repo, engine=None)

    frames = await service.load_frames("btc_jpy", limit=100, now_ms=base + 2_000_000)

    assert len(frames["1min"]) == 1
    assert len(frames["5min"]) == 0
    assert frames["1min"][0].timestamp == base


@pytest.mark.asyncio
async def test_load_frames_validates_per_timeframe_lookback_limit():
    service = BacktestService(FakeCandleRepository([]), engine=None)
    with pytest.raises(ValueError, match="6000"):
        await service.load_frames("btc_jpy", limit=6001)
