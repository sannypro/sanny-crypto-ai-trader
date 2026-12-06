from decimal import Decimal

import pytest

from sanny_crypto.backtest.engine import ShortTermBacktestEngine
from sanny_crypto.backtest.service import BacktestService
from sanny_crypto.market_data.models import NormalizedMarketEvent


def make_event(pair, interval, index, duration, *, received_at, close="101"):
    timestamp = index * duration
    payload = {
        "pair": pair,
        "interval": interval,
        "open": "100",
        "high": "102",
        "low": "99",
        "close": close,
        "volume": "1000",
        "timestamp": timestamp,
        "is_closed": True,
    }
    return NormalizedMarketEvent(
        event_id=f"{(interval + str(index) + str(received_at)).encode().hex():0<64}"[:64],
        exchange="bitbank",
        pair=pair,
        event_type="candle",
        source="aggregated_trade",
        event_timestamp_ms=timestamp,
        received_at_ms=received_at,
        payload=payload,
    )


class FakeCandleRepository:
    def __init__(self, events):
        self.events = events
        self.requested_limits = []
        self.requested_timeouts = []
        self.requested_starts = []
        self.active_reads = 0
        self.max_active_reads = 0

    async def list_candle_events(
        self, *, pair, interval=None, limit=12000, statement_timeout_ms=None, start_timestamp_ms=None
    ):
        import asyncio

        self.requested_limits.append((interval, limit))
        self.requested_timeouts.append(statement_timeout_ms)
        self.requested_starts.append(start_timestamp_ms)
        self.active_reads += 1
        self.max_active_reads = max(self.max_active_reads, self.active_reads)
        try:
            await asyncio.sleep(0)
            return [
                item for item in self.events
                if item.pair == pair and (interval is None or item.payload["interval"] == interval)
            ]
        finally:
            self.active_reads -= 1


@pytest.mark.asyncio
async def test_backtest_service_loads_candles_per_interval_and_latest_revision():
    rows = []
    for interval, duration in (("1min", 60_000), ("5min", 300_000), ("15min", 900_000)):
        for index in range(60):
            rows.append(make_event("btc_jpy", interval, index, duration, received_at=index + 100))
    rows.append(make_event("btc_jpy", "1min", 59, 60_000, received_at=9999, close="101"))
    repository = FakeCandleRepository(rows)
    service = BacktestService(repository, ShortTermBacktestEngine())

    frames = await service.load_frames("btc_jpy", limit=60, now_ms=10_000_000)

    assert repository.requested_limits == [("1min", 60), ("5min", 60), ("15min", 60)]
    assert repository.max_active_reads == 1
    assert repository.requested_timeouts == [15_000, 15_000, 15_000]
    assert repository.requested_starts == [None, None, None]
    assert len(frames["1min"]) == 60
    assert len(frames["5min"]) == 60
    assert len(frames["15min"]) == 60
    assert frames["1min"][-1].close == Decimal("101")


@pytest.mark.asyncio
async def test_backtest_service_fails_closed_when_a_required_timeframe_is_missing():
    rows = [
        make_event("btc_jpy", "1min", index, 60_000, received_at=index + 1)
        for index in range(60)
    ]
    service = BacktestService(FakeCandleRepository(rows), ShortTermBacktestEngine())

    with pytest.raises(LookupError, match="5min, 15min"):
        await service.run(
            "btc_jpy", "trend_pullback", limit=60,
            initial_capital_jpy=Decimal("100000"),
            taker_fee_bps_per_side=Decimal("12"),
            slippage_bps_per_side=Decimal("5"),
            spread_cost_buffer_bps=Decimal("10"),
            quantity_step=Decimal("0.0001"),
            now_ms=10_000_000,
        )



@pytest.mark.asyncio
async def test_backtest_service_accepts_full_validation_history_window():
    repository = FakeCandleRepository([])
    service = BacktestService(repository, ShortTermBacktestEngine())
    frames = await service.load_frames("btc_jpy", limit=12000, now_ms=10_000_000)
    assert repository.requested_limits == [
        ("1min", 12000), ("5min", 12000), ("15min", 12000)
    ]
    assert repository.max_active_reads == 1
    assert repository.requested_timeouts == [15_000, 15_000, 15_000]
    assert all(not rows for rows in frames.values())


@pytest.mark.asyncio
async def test_backtest_service_rejects_lookback_above_supported_history():
    service = BacktestService(FakeCandleRepository([]), ShortTermBacktestEngine())
    with pytest.raises(ValueError, match="12000"):
        await service.load_frames("btc_jpy", limit=12001)



@pytest.mark.asyncio
async def test_backtest_service_accepts_exact_per_interval_history_limits():
    repository = FakeCandleRepository([])
    service = BacktestService(repository, ShortTermBacktestEngine())

    await service.load_frames(
        "btc_jpy",
        limit=12000,
        interval_limits={"1min": 9600, "5min": 1920, "15min": 640},
        log_progress=True,
        now_ms=10_000_000,
    )

    assert repository.requested_limits == [
        ("1min", 9600),
        ("5min", 1920),
        ("15min", 640),
    ]
    assert repository.max_active_reads == 1
    assert repository.requested_timeouts == [15_000, 15_000, 15_000]


@pytest.mark.asyncio
async def test_backtest_service_rejects_invalid_per_interval_history_limits():
    service = BacktestService(FakeCandleRepository([]), ShortTermBacktestEngine())
    with pytest.raises(ValueError, match="Per-interval"):
        await service.load_frames(
            "btc_jpy",
            limit=12000,
            interval_limits={"1min": 12001},
        )
