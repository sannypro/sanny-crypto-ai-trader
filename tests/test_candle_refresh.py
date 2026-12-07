import asyncio
from decimal import Decimal

import pytest

from sanny_crypto.exchange.bitbank.models import Candle
from sanny_crypto.market_data.candle_refresh import (
    refresh_recent_candles,
    run_candle_refresh_worker,
)
from sanny_crypto.market_data.models import IngestSummary


class FakeCandleClient:
    def __init__(self, now_ms: int, *, fail_on: tuple[str, str] | None = None):
        self.now_ms = now_ms
        self.fail_on = fail_on
        self.calls: list[tuple[str, str]] = []
        self.priorities: list[tuple[str, str, bool]] = []

    async def get_candlesticks(self, pair, interval, date=None, **kwargs):
        self.calls.append((pair, interval))
        self.priorities.append((pair, interval, bool(kwargs.get("priority", False))))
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
    assert client.priorities == [
        ("btc_jpy", "1min", True),
        ("btc_jpy", "5min", False),
        ("btc_jpy", "15min", False),
    ]
    assert result["request_ms_avg"] >= 0
    assert result["request_ms_p95"] >= 0
    assert result["request_ms_max"] >= 0
    assert result["ingest_ms_avg"] >= 0
    assert result["ingest_ms_p95"] >= 0
    assert result["ingest_ms_max"] >= 0
    assert result["lock_wait_ms_avg"] >= 0
    assert result["persist_ms_avg"] >= 0
    assert len(processor.calls) == 1
    assert all(source == "rest_historical" for source, _ in processor.calls)
    assert [len(candles) for _, candles in processor.calls] == [3]
    assert result["ingest_batches"] == 1



@pytest.mark.asyncio
async def test_refresh_prioritizes_configured_pairs_and_bounds_pair_concurrency():
    now_ms = 1_800_000_000_000
    client = FakeCandleClient(now_ms)
    processor = FakeCandleProcessor()
    active = 0
    max_active = 0
    original_get = client.get_candlesticks

    async def tracked_get(pair, interval, date=None, **kwargs):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        try:
            await asyncio.sleep(0.01)
            return await original_get(pair, interval, date, **kwargs)
        finally:
            active -= 1

    client.get_candlesticks = tracked_get
    result = await refresh_recent_candles(
        client,
        processor,
        ["btc_jpy", "ada_jpy", "eth_jpy", "xrp_jpy", "bnb_jpy"],
        priority_pairs=["eth_jpy", "btc_jpy", "xrp_jpy"],
        pair_concurrency=2,
        request_spacing_seconds=0,
        now_ms=now_ms,
    )

    first_interval_pairs = [
        pair for pair, interval in client.calls if interval == "1min"
    ]
    assert first_interval_pairs == [
        "eth_jpy", "btc_jpy", "xrp_jpy", "ada_jpy", "bnb_jpy"
    ]
    assert 1 < max_active <= 2
    assert result["requests"] == 15
    assert result["failures"] == 0



@pytest.mark.asyncio
async def test_refresh_worker_forwards_priority_and_concurrency_settings(monkeypatch):
    import sanny_crypto.market_data.candle_refresh as module

    stop_event = asyncio.Event()
    captured = {}

    async def fake_refresh(client, processor, pairs, **kwargs):
        captured[tuple(kwargs["intervals"])] = kwargs
        if len(captured) == 2:
            stop_event.set()
        return {
            "requests": 0,
            "candles_received": 0,
            "candles_selected": 0,
            "accepted": 0,
            "duplicates": 0,
            "failures": 0,
        }

    monkeypatch.setattr(module, "refresh_recent_candles", fake_refresh)
    await run_candle_refresh_worker(
        object(),
        object(),
        ["btc_jpy", "eth_jpy"],
        stop_event=stop_event,
        interval_seconds=30,
        priority_pairs=["eth_jpy", "btc_jpy"],
        pair_concurrency=3,
    )

    assert set(captured) == {("1min",), ("5min", "15min")}
    assert all(item["priority_pairs"] == ["eth_jpy", "btc_jpy"] for item in captured.values())
    assert all(item["pair_concurrency"] == 3 for item in captured.values())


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
    assert len(processor.calls) == 1
    assert len(processor.calls[0][1]) == 5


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


@pytest.mark.asyncio
async def test_refresh_can_fetch_only_selected_intervals():
    now_ms = 1_800_000_000_000
    client = FakeCandleClient(now_ms)
    processor = FakeCandleProcessor()

    result = await refresh_recent_candles(
        client,
        processor,
        ["btc_jpy", "eth_jpy"],
        intervals=("1min",),
        request_spacing_seconds=0,
        now_ms=now_ms,
    )

    assert result["requests"] == 2
    assert [interval for _, interval in client.calls] == ["1min", "1min"]
    assert result["failures"] == 0
    assert len(processor.calls) == 1
    assert len(processor.calls[0][1]) == 2


@pytest.mark.asyncio
async def test_refresh_rejects_empty_or_unsupported_interval_selection():
    client = FakeCandleClient(1_800_000_000_000)
    processor = FakeCandleProcessor()

    with pytest.raises(ValueError, match="supported intervals"):
        await refresh_recent_candles(
            client, processor, ["btc_jpy"], intervals=(), request_spacing_seconds=0
        )
    with pytest.raises(ValueError, match="supported intervals"):
        await refresh_recent_candles(
            client, processor, ["btc_jpy"], intervals=("2min",), request_spacing_seconds=0
        )






@pytest.mark.asyncio
async def test_slow_refresh_does_not_block_repeated_fast_refresh(monkeypatch):
    import sanny_crypto.market_data.candle_refresh as module

    stop_event = asyncio.Event()
    slow_started = asyncio.Event()
    release_slow = asyncio.Event()
    fast_calls = 0

    async def fake_refresh(client, processor, pairs, **kwargs):
        nonlocal fast_calls
        intervals = kwargs["intervals"]
        if intervals == ("5min", "15min"):
            slow_started.set()
            await release_slow.wait()
        else:
            fast_calls += 1
            await asyncio.sleep(0)
            if fast_calls == 2:
                release_slow.set()
                stop_event.set()
        return {
            "requests": 0,
            "candles_received": 0,
            "candles_selected": 0,
            "accepted": 0,
            "duplicates": 0,
            "failures": 0,
        }

    async def immediate_wait_for(awaitable, timeout):
        await asyncio.sleep(0)
        if stop_event.is_set():
            return await awaitable
        awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(module, "refresh_recent_candles", fake_refresh)
    monkeypatch.setattr(module.asyncio, "wait_for", immediate_wait_for)
    await run_candle_refresh_worker(
        object(),
        object(),
        ["btc_jpy"],
        stop_event=stop_event,
        interval_seconds=30,
    )

    assert slow_started.is_set()
    assert fast_calls == 2


def test_slow_refresh_interval_protects_one_minute_freshness():
    from sanny_crypto.market_data.candle_refresh import SLOW_REFRESH_INTERVAL_SECONDS

    assert SLOW_REFRESH_INTERVAL_SECONDS == 600



@pytest.mark.asyncio
async def test_refresh_overrun_does_not_add_a_full_cadence_delay(monkeypatch):
    from types import SimpleNamespace

    import sanny_crypto.market_data.candle_refresh as module

    stop_event = asyncio.Event()
    clock = 0.0
    refresh_calls = 0
    wait_timeouts = []

    def fake_monotonic():
        return clock

    async def fake_refresh(client, processor, pairs, **kwargs):
        nonlocal clock, refresh_calls
        refresh_calls += 1
        intervals = tuple(kwargs["intervals"])
        # Both loops exceed their respective cadence. The next delay must be
        # zero instead of adding another 30 seconds / 10 minutes after work.
        clock += 40.0 if intervals == ("1min",) else 700.0
        return {
            "requests": 0,
            "candles_received": 0,
            "candles_selected": 0,
            "accepted": 0,
            "duplicates": 0,
            "failures": 0,
        }

    async def fake_wait_for(awaitable, timeout):
        wait_timeouts.append(timeout)
        if len(wait_timeouts) == 2:
            stop_event.set()
        return await awaitable

    monkeypatch.setattr(module, "refresh_recent_candles", fake_refresh)
    # Isolate the fake clock from asyncio's own event-loop clock.
    monkeypatch.setattr(
        module, "time", SimpleNamespace(monotonic=fake_monotonic)
    )
    monkeypatch.setattr(module.asyncio, "wait_for", fake_wait_for)

    await run_candle_refresh_worker(
        object(),
        object(),
        ["btc_jpy"],
        stop_event=stop_event,
        interval_seconds=30,
    )

    assert refresh_calls == 2
    assert wait_timeouts == [0.0, 0.0]


@pytest.mark.asyncio
async def test_refresh_batches_four_pairs_into_one_ingest_call():
    now_ms = 1_800_000_000_000
    client = FakeCandleClient(now_ms)
    processor = FakeCandleProcessor()

    result = await refresh_recent_candles(
        client,
        processor,
        ["btc_jpy", "eth_jpy", "xrp_jpy", "ada_jpy", "sol_jpy"],
        intervals=("1min",),
        pair_concurrency=2,
        request_spacing_seconds=0,
        now_ms=now_ms,
    )

    assert result["requests"] == 5
    assert result["ingest_batches"] == 2
    assert [len(candles) for _, candles in processor.calls] == [4, 1]
    assert result["accepted"] == 5
