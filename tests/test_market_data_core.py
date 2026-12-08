import asyncio
import time
from decimal import Decimal

import pytest

from sanny_crypto.exchange.bitbank.models import Candle, Ticker, Transaction
from sanny_crypto.exchange.bitbank.stream import PublicStreamEvent
from sanny_crypto.market_data.aggregation import CandleAggregator
from sanny_crypto.market_data.models import NormalizedMarketEvent
from sanny_crypto.market_data.normalization import candle_event, ticker_event
from sanny_crypto.market_data.processor import MarketDataProcessor
from sanny_crypto.market_data.quality import DataQualityGate


class MemoryRepository:
    def __init__(self):
        self.events = {}
        self.active_writes = 0
        self.max_active_writes = 0
        self.single_append_calls = 0
        self.batch_append_calls = 0
        self.batch_id_append_calls = 0

    async def _enter_write(self):
        self.active_writes += 1
        self.max_active_writes = max(self.max_active_writes, self.active_writes)
        await asyncio.sleep(0.01)

    async def _leave_write(self):
        self.active_writes -= 1

    async def append_event(self, event):
        self.single_append_calls += 1
        await self._enter_write()
        try:
            if event.event_id in self.events:
                return False
            self.events[event.event_id] = event
            return True
        finally:
            await self._leave_write()

    async def append_events(self, events):
        self.batch_append_calls += 1
        await self._enter_write()
        try:
            inserted = 0
            for event in events:
                if event.event_id not in self.events:
                    self.events[event.event_id] = event
                    inserted += 1
            return inserted
        finally:
            await self._leave_write()

    async def append_events_with_ids(self, events):
        self.batch_id_append_calls += 1
        await self._enter_write()
        try:
            inserted_ids = set()
            for event in events:
                if event.event_id not in self.events:
                    self.events[event.event_id] = event
                    inserted_ids.add(event.event_id)
            return inserted_ids
        finally:
            await self._leave_write()

    async def list_events(self, *, limit=100, pair=None, event_type=None):
        events = list(self.events.values())
        if pair:
            events = [event for event in events if event.pair == pair]
        if event_type:
            events = [event for event in events if event.event_type == event_type]
        return sorted(events, key=lambda event: event.received_at_ms, reverse=True)[:limit]


def _ticker(timestamp=1_700_000_000_000, last="100"):
    return Ticker(
        pair="btc_jpy",
        sell=Decimal("101"),
        buy=Decimal("99"),
        high=Decimal("110"),
        low=Decimal("90"),
        open=Decimal("95"),
        last=Decimal(last),
        vol=Decimal("10"),
        timestamp=timestamp,
    )


def _trade(transaction_id, timestamp, price, amount="0.5"):
    return Transaction(
        transaction_id=transaction_id,
        side="buy",
        price=Decimal(price),
        amount=Decimal(amount),
        executed_at=timestamp,
    )


def test_normalizer_uses_decimal_strings_and_stable_identity():
    first = ticker_event(_ticker(), received_at_ms=1_700_000_000_100)
    second = ticker_event(_ticker(), received_at_ms=1_700_000_000_200)
    assert first.payload["last"] == "100"
    assert first.event_id == second.event_id
    assert first.event_id == ticker_event(_ticker(), source="socketio").event_id
    assert first.event_timestamp_ms == 1_700_000_000_000


def test_quality_gate_rejects_duplicate_stale_future_and_backwards_events():
    gate = DataQualityGate(future_tolerance_ms=100)
    event = ticker_event(_ticker(timestamp=1_000), received_at_ms=1_000)
    assert gate.check(event, now_ms=1_000).status == "accepted"
    assert gate.check(event, now_ms=1_000).status == "duplicate"

    stale_gate = DataQualityGate(max_event_age_ms={"ticker": 10})
    assert stale_gate.check(event, now_ms=1_100).status == "stale"

    future = ticker_event(_ticker(timestamp=2_000))
    assert gate.check(future, now_ms=1_000).status == "future_timestamp"
    historical_future = ticker_event(_ticker(timestamp=2_000), source="rest_historical")
    assert gate.check(historical_future, now_ms=1_000).status == "future_timestamp"

    newer = ticker_event(_ticker(timestamp=1_050, last="105"))
    older = ticker_event(_ticker(timestamp=1_025, last="104"))
    assert gate.check(newer, now_ms=1_050).status == "accepted"
    assert gate.check(older, now_ms=1_050).status == "out_of_order"


def test_candle_aggregation_builds_ohlcv_and_closes_previous_bucket():
    aggregator = CandleAggregator(intervals=("1min", "5min"))
    first = aggregator.add_trade(
        pair="btc_jpy", price=Decimal("100"), amount=Decimal("0.2"), timestamp_ms=61_000
    )
    assert first[0].open == Decimal("100")
    assert first[0].volume == Decimal("0.2")
    second = aggregator.add_trade(
        pair="btc_jpy", price=Decimal("105"), amount=Decimal("0.3"), timestamp_ms=80_000
    )
    minute = next(candle for candle in second if candle.interval == "1min")
    assert minute.high == Decimal("105")
    assert minute.close == Decimal("105")
    assert minute.volume == Decimal("0.5")

    third = aggregator.add_trade(
        pair="btc_jpy", price=Decimal("98"), amount=Decimal("0.1"), timestamp_ms=121_000
    )
    closed_minute = [candle for candle in third if candle.interval == "1min" and candle.is_closed]
    assert closed_minute
    assert closed_minute[0].close == Decimal("105")


@pytest.mark.asyncio
async def test_processor_ingests_ticker_and_deduplicates_it():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    now_ms = int(time.time() * 1000)
    ticker = _ticker(timestamp=now_ms)
    assert await processor.ingest_ticker(ticker, received_at_ms=ticker.timestamp) == "accepted"
    assert await processor.ingest_ticker(ticker, received_at_ms=ticker.timestamp + 1) == "duplicate"
    assert len(repo.events) == 1


@pytest.mark.asyncio
async def test_processor_bulk_ingests_historical_candles_and_counts_duplicates():
    from sanny_crypto.exchange.bitbank.models import Candle

    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    candles = [
        Candle(
            pair="btc_jpy", interval="1min",
            open=Decimal("100"), high=Decimal("101"), low=Decimal("99"),
            close=Decimal("100.5"), volume=Decimal("10"), timestamp=timestamp,
        )
        for timestamp in (1_700_000_000_000, 1_700_000_060_000)
    ]

    first = await processor.ingest_candles(candles, received_at_ms=1_700_000_120_000)
    second = await processor.ingest_candles(candles, received_at_ms=1_700_000_120_001)

    assert first.accepted == 2
    assert second.duplicates == 2
    assert len(repo.events) == 2


@pytest.mark.asyncio
async def test_processor_serializes_stream_and_bulk_candle_database_writes():
    from sanny_crypto.exchange.bitbank.models import Candle

    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    now_ms = int(time.time() * 1000)
    ticker = _ticker(timestamp=now_ms)
    candle = Candle(
        pair="eth_jpy",
        interval="1min",
        open=Decimal("100"),
        high=Decimal("101"),
        low=Decimal("99"),
        close=Decimal("100.5"),
        volume=Decimal("10"),
        timestamp=now_ms - 60_000,
    )

    await asyncio.gather(
        processor.ingest_ticker(ticker, received_at_ms=now_ms),
        processor.ingest_candles([candle], received_at_ms=now_ms),
        processor.ingest_ticker(
            _ticker(timestamp=now_ms + 1, last="101"),
            received_at_ms=now_ms + 1,
        ),
    )

    assert repo.max_active_writes == 1
    assert repo.active_writes == 0


@pytest.mark.asyncio
async def test_processor_orders_trades_then_creates_aggregated_candles():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    # Fixed past 15-minute boundary avoids wall-clock phase and future-candle rejection.
    # Trades straddle 1min, 5min and 15min buckets deterministically.
    base = 1_700_000_100_000
    summary = await processor.ingest_transactions(
        "btc_jpy",
        [
            _trade(2, base - 56_000, "105"),
            _trade(1, base - 57_000, "100"),
            _trade(3, base + 1_000, "98"),
        ],
        received_at_ms=base + 2_000,
    )
    assert summary.accepted == 3
    stored = list(repo.events.values())
    assert sum(item.event_type == "trade" for item in stored) == 3
    candles = [item for item in stored if item.event_type == "candle"]
    assert candles
    assert all(item.payload["is_closed"] is True for item in candles)
    assert repo.batch_id_append_calls == 1
    assert processor.metrics["unclosed_candle_updates_skipped"] > 0


@pytest.mark.asyncio
async def test_stream_ticker_payload_is_normalized():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    timestamp = int(time.time() * 1000)
    event = PublicStreamEvent(
        room_name="ticker_btc_jpy",
        channel="ticker",
        pair="btc_jpy",
        data=_ticker(timestamp=timestamp).model_dump(mode="json", exclude={"pair"}),
        received_at_ms=timestamp + 5,
    )
    summary = await processor.ingest_stream_event(event)
    assert summary.accepted == 1
    assert next(iter(repo.events.values())).source == "socketio"


@pytest.mark.asyncio
async def test_historical_candles_are_not_rejected_as_stale():
    from sanny_crypto.exchange.bitbank.models import Candle

    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    candle = Candle(
        pair="btc_jpy",
        interval="1min",
        open=Decimal("1"),
        high=Decimal("2"),
        low=Decimal("0.5"),
        close=Decimal("1.5"),
        volume=Decimal("10"),
        timestamp=1,
    )
    summary = await processor.ingest_candles([candle], received_at_ms=10)
    assert summary.accepted == 1


def test_market_event_contract_requires_sha256_event_id():
    import pytest

    with pytest.raises(ValueError):
        NormalizedMarketEvent(
            event_id="bad",
            pair="btc_jpy",
            event_type="ticker",
            source="rest",
            event_timestamp_ms=1,
            received_at_ms=1,
            payload={},
        )

def test_quality_gate_can_defer_state_commit_until_persistence_succeeds():
    gate = DataQualityGate()
    event = ticker_event(_ticker(timestamp=1_000), received_at_ms=1_000)

    assert gate.check(event, now_ms=1_000, commit=False).status == "accepted"
    assert gate.check(event, now_ms=1_000, commit=False).status == "accepted"
    gate.commit(event)
    assert gate.check(event, now_ms=1_000).status == "duplicate"


@pytest.mark.asyncio
async def test_failed_event_write_does_not_poison_quality_gate_retry():
    class FailOnceRepository:
        def __init__(self):
            self.calls = 0

        async def append_event(self, event):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary database failure")
            return True

    now_ms = int(time.time() * 1000)
    event = ticker_event(_ticker(timestamp=now_ms), received_at_ms=now_ms)
    processor = MarketDataProcessor(FailOnceRepository())

    with pytest.raises(RuntimeError, match="temporary database failure"):
        await processor.ingest_event(event, now_ms=now_ms)

    assert await processor.ingest_event(event, now_ms=now_ms) == "accepted"


@pytest.mark.asyncio
async def test_failed_candle_batch_write_does_not_poison_quality_gate_retry():
    from sanny_crypto.exchange.bitbank.models import Candle

    class FailOnceBatchRepository:
        def __init__(self):
            self.calls = 0

        async def append_events(self, events):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary batch failure")
            return len(events)

    now_ms = int(time.time() * 1000)
    candle = Candle(
        pair="btc_jpy", interval="1min",
        open=Decimal("100"), high=Decimal("101"), low=Decimal("99"),
        close=Decimal("100.5"), volume=Decimal("10"),
        timestamp=now_ms - 60_000,
    )
    processor = MarketDataProcessor(FailOnceBatchRepository())

    with pytest.raises(RuntimeError, match="temporary batch failure"):
        await processor.ingest_candles([candle], received_at_ms=now_ms)

    retry = await processor.ingest_candles([candle], received_at_ms=now_ms + 1)
    assert retry.accepted == 1

@pytest.mark.asyncio
async def test_stream_trade_freshness_uses_receive_time_not_queue_dequeue_time():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    now_ms = int(time.time() * 1000)
    received_at_ms = now_ms - 90_000

    summary = await processor.ingest_transactions(
        "btc_jpy",
        [_trade(701, received_at_ms - 30_000, "100")],
        source="socketio",
        received_at_ms=received_at_ms,
    )

    assert summary.accepted == 1
    assert summary.stale == 0
    assert sum(event.event_type == "trade" for event in repo.events.values()) == 1


@pytest.mark.asyncio
async def test_stream_trade_stale_and_future_limits_are_still_checked_at_receive_time():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    now_ms = int(time.time() * 1000)
    received_at_ms = now_ms - 90_000

    stale = await processor.ingest_transactions(
        "btc_jpy",
        [_trade(702, received_at_ms - 60_001, "100")],
        source="socketio",
        received_at_ms=received_at_ms,
    )
    future = await processor.ingest_transactions(
        "btc_jpy",
        [_trade(703, received_at_ms + 10_001, "101")],
        source="socketio",
        received_at_ms=received_at_ms,
    )

    assert stale.stale == 1
    assert stale.accepted == 0
    assert future.future_timestamp == 1
    assert future.accepted == 0
    assert repo.events == {}


@pytest.mark.asyncio
async def test_fallback_trade_ingestion_uses_receive_time_for_freshness():
    class AppendOnlyRepository:
        def __init__(self):
            self.events = {}

        async def append_event(self, event):
            self.events[event.event_id] = event
            return True

    repo = AppendOnlyRepository()
    processor = MarketDataProcessor(repo)
    now_ms = int(time.time() * 1000)
    received_at_ms = now_ms - 90_000

    summary = await processor.ingest_transactions(
        "btc_jpy",
        [_trade(704, received_at_ms - 30_000, "100")],
        source="socketio",
        received_at_ms=received_at_ms,
    )

    assert summary.accepted == 1
    assert summary.stale == 0
    assert len(repo.events) == 1


@pytest.mark.asyncio
async def test_duplicate_stream_trades_are_not_reinserted_or_replayed_to_aggregator():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    now_ms = int(time.time() * 1000)
    transactions = [
        _trade(501, now_ms - 2_000, "100"),
        _trade(502, now_ms - 1_000, "101"),
    ]

    first = await processor.ingest_transactions(
        "btc_jpy", transactions, source="socketio", received_at_ms=now_ms,
    )
    second = await processor.ingest_transactions(
        "btc_jpy", transactions, source="socketio", received_at_ms=now_ms + 1,
    )

    assert first.accepted == 2
    assert second.duplicates == 2
    assert repo.batch_id_append_calls == 1
    assert sum(event.event_type == "trade" for event in repo.events.values()) == 2

@pytest.mark.asyncio
async def test_recent_historical_candle_cache_skips_repeated_db_batch_after_gate_eviction():
    repository = MemoryRepository()
    processor = MarketDataProcessor(
        repository, quality_gate=DataQualityGate(dedupe_capacity=1)
    )
    now_ms = int(time.time() * 1000)
    candles = [
        Candle(
            pair="btc_jpy", interval="1min",
            open=Decimal("100"), high=Decimal("101"), low=Decimal("99"),
            close=Decimal("100.5"), volume=Decimal("10"),
            timestamp=now_ms - offset * 60_000,
        )
        for offset in (1, 2, 3)
    ]

    first = await processor.ingest_candles(candles, received_at_ms=now_ms)
    second = await processor.ingest_candles(candles, received_at_ms=now_ms + 1)

    assert first.accepted == 3
    assert second.duplicates == 3
    assert repository.batch_append_calls == 1
    assert len(processor._recent_historical_candle_ids) == 3


def test_recent_historical_candle_cache_evicts_oldest_ids_at_capacity():
    processor = MarketDataProcessor(MemoryRepository())
    processor._historical_candle_id_cache_capacity = 2
    now_ms = int(time.time() * 1000)
    events = [
        candle_event(
            Candle(
                pair="btc_jpy", interval="1min",
                open=Decimal("100"), high=Decimal("101"), low=Decimal("99"),
                close=Decimal("100.5"), volume=Decimal("10"),
                timestamp=now_ms - offset * 60_000,
            ),
            source="rest_historical",
            received_at_ms=now_ms,
        )
        for offset in (3, 2, 1)
    ]

    for event in events:
        processor._remember_recent_historical_candle(event, now_ms=now_ms)

    assert len(processor._recent_historical_candle_ids) == 2
    assert events[0].event_id not in processor._recent_historical_candle_ids
    assert events[1].event_id in processor._recent_historical_candle_ids
    assert events[2].event_id in processor._recent_historical_candle_ids


@pytest.mark.asyncio
async def test_candle_ingest_reports_write_lock_wait_and_repository_time():
    from sanny_crypto.exchange.bitbank.models import Candle

    ticker_started = asyncio.Event()
    release_ticker = asyncio.Event()

    class TimedRepository(MemoryRepository):
        async def append_event(self, event):
            ticker_started.set()
            await release_ticker.wait()
            return True

        async def append_events(self, events):
            await asyncio.sleep(0.02)
            return len(events)

    now_ms = int(time.time() * 1000)
    processor = MarketDataProcessor(TimedRepository())
    ticker_task = asyncio.create_task(
        processor.ingest_ticker(_ticker(timestamp=now_ms), received_at_ms=now_ms)
    )
    await asyncio.wait_for(ticker_started.wait(), timeout=1)
    candle = Candle(
        pair="btc_jpy",
        interval="1min",
        open=Decimal("100"),
        high=Decimal("101"),
        low=Decimal("99"),
        close=Decimal("100.5"),
        volume=Decimal("10"),
        timestamp=now_ms - 60_000,
    )
    candle_task = asyncio.create_task(
        processor.ingest_candles([candle], received_at_ms=now_ms)
    )
    await asyncio.sleep(0.02)
    release_ticker.set()
    await ticker_task
    summary = await candle_task

    assert summary.write_lock_wait_ms >= 10
    assert summary.repository_write_ms >= 15
    assert "write_lock_wait_ms" not in summary.model_dump()
    assert "repository_write_ms" not in summary.model_dump()


def test_stream_timing_window_drains_without_resetting_cumulative_metrics():
    processor = MarketDataProcessor(MemoryRepository())
    processor._record_stream_timing("stream_ticker", "lock_wait", 10)
    processor._record_stream_timing("stream_ticker", "lock_wait", 30)
    processor._record_stream_timing("stream_ticker", "repository_write", 40)

    first = processor.drain_stream_timing_window()
    assert first["stream_ticker_lock_wait_count"] == 2
    assert first["stream_ticker_lock_wait_total_ms"] == 40
    assert first["stream_ticker_lock_wait_max_ms"] == 30
    assert first["stream_ticker_repository_write_count"] == 1
    assert processor.drain_stream_timing_window() == {}
    assert processor.metrics["stream_ticker_lock_wait_count"] == 2
    assert processor.metrics["stream_ticker_lock_wait_total_ms"] == 40

    
def test_processor_drains_repository_write_subphase_window():
    class TimedRepository(MemoryRepository):
        def __init__(self):
            super().__init__()
            self.window = {
                "repository_sql_execute_count": 2,
                "repository_sql_execute_total_ms": 2400,
                "repository_sql_execute_max_ms": 1300,
            }

        def drain_write_timing_window(self):
            snapshot = dict(self.window)
            self.window.clear()
            return snapshot

    processor = MarketDataProcessor(TimedRepository())
    processor._record_stream_timing("stream_ticker", "lock_wait", 25)

    first = processor.drain_stream_timing_window()
    assert first["stream_ticker_lock_wait_count"] == 1
    assert first["repository_sql_execute_count"] == 2
    assert first["repository_sql_execute_total_ms"] == 2400
    assert processor.drain_stream_timing_window() == {}


@pytest.mark.asyncio
async def test_processor_batches_transaction_envelopes_in_one_write_and_keeps_receive_times():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    received_first = int(time.time() * 1000) - 2_000
    received_second = received_first + 500
    events = [
        PublicStreamEvent(
            room_name="transactions_btc_jpy",
            channel="transactions",
            pair="btc_jpy",
            data={"transactions": [
                _trade(801, received_first - 1_000, "100"),
                _trade(802, received_first - 900, "101"),
            ]},
            received_at_ms=received_first,
        ),
        PublicStreamEvent(
            room_name="transactions_eth_jpy",
            channel="transactions",
            pair="eth_jpy",
            data={"transactions": [
                _trade(803, received_second - 800, "200"),
            ]},
            received_at_ms=received_second,
        ),
    ]

    summary = await processor.ingest_transaction_events(events)

    assert summary.accepted == 3
    assert summary.duplicates == 0
    assert repo.batch_id_append_calls == 1
    trades = [event for event in repo.events.values() if event.event_type == "trade"]
    assert [event.pair for event in trades] == ["btc_jpy", "btc_jpy", "eth_jpy"]
    assert [event.received_at_ms for event in trades] == [
        received_first, received_first, received_second,
    ]


@pytest.mark.asyncio
async def test_processor_transaction_batch_preserves_per_pair_order_and_outcomes():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    received_at = int(time.time() * 1000) - 1_000
    events = [
        PublicStreamEvent(
            room_name="transactions_btc_jpy",
            channel="transactions",
            pair="btc_jpy",
            data={"transactions": [_trade(811, received_at - 1_000, "100")]},
            received_at_ms=received_at,
        ),
        PublicStreamEvent(
            room_name="transactions_btc_jpy",
            channel="transactions",
            pair="btc_jpy",
            data={"transactions": [_trade(812, received_at - 2_000, "99")]},
            received_at_ms=received_at + 100,
        ),
    ]

    summary = await processor.ingest_transaction_events(events)

    assert summary.accepted == 1
    assert summary.out_of_order == 1
    trades = [event for event in repo.events.values() if event.event_type == "trade"]
    assert len(trades) == 1
    assert trades[0].event_timestamp_ms == received_at - 1_000


@pytest.mark.asyncio
async def test_processor_transaction_batch_checks_freshness_at_each_envelopes_receive_time():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    received_at = int(time.time() * 1000) - 90_000
    events = [
        PublicStreamEvent(
            room_name="transactions_btc_jpy",
            channel="transactions",
            pair="btc_jpy",
            data={"transactions": [_trade(821, received_at - 30_000, "100")]},
            received_at_ms=received_at,
        ),
        PublicStreamEvent(
            room_name="transactions_eth_jpy",
            channel="transactions",
            pair="eth_jpy",
            data={"transactions": [_trade(822, received_at - 60_001, "200")]},
            received_at_ms=received_at,
        ),
    ]

    summary = await processor.ingest_transaction_events(events)

    assert summary.accepted == 1
    assert summary.stale == 1
    assert {event.pair for event in repo.events.values() if event.event_type == "trade"} == {
        "btc_jpy"
    }


@pytest.mark.asyncio
async def test_processor_transaction_batch_does_not_commit_quality_state_on_write_failure():
    class FailOnceRepository(MemoryRepository):
        def __init__(self):
            super().__init__()
            self.fail_once = True

        async def append_events_with_ids(self, events):
            if self.fail_once:
                self.fail_once = False
                raise RuntimeError("synthetic transaction batch failure")
            return await super().append_events_with_ids(events)

    repo = FailOnceRepository()
    processor = MarketDataProcessor(repo)
    received_at = int(time.time() * 1000)
    event = PublicStreamEvent(
        room_name="transactions_btc_jpy",
        channel="transactions",
        pair="btc_jpy",
        data={"transactions": [_trade(831, received_at - 1_000, "100")]},
        received_at_ms=received_at,
    )

    with pytest.raises(RuntimeError, match="synthetic transaction batch failure"):
        await processor.ingest_transaction_events([event, event])

    retry = await processor.ingest_transaction_events([event, event])

    assert retry.accepted == 1
    assert retry.duplicates == 1
    assert len([item for item in repo.events.values() if item.event_type == "trade"]) == 1
    assert repo.batch_id_append_calls == 1


@pytest.mark.asyncio
async def test_processor_transaction_batch_persists_closed_candles_after_trade_batch():
    repo = MemoryRepository()
    processor = MarketDataProcessor(repo)
    current_ms = int(time.time() * 1000)
    minute_base = (current_ms // 60_000 - 2) * 60_000
    first_received = minute_base + 10_000
    second_received = minute_base + 70_000
    events = [
        PublicStreamEvent(
            room_name="transactions_btc_jpy",
            channel="transactions",
            pair="btc_jpy",
            data={"transactions": [_trade(841, first_received, "100")]},
            received_at_ms=first_received,
        ),
        PublicStreamEvent(
            room_name="transactions_btc_jpy",
            channel="transactions",
            pair="btc_jpy",
            data={"transactions": [_trade(842, second_received, "101")]},
            received_at_ms=second_received,
        ),
    ]

    summary = await processor.ingest_transaction_events(events)

    candles = [
        event for event in repo.events.values()
        if event.event_type == "candle" and event.payload["interval"] == "1min"
    ]
    assert summary.accepted == 2
    assert len(candles) == 1
    assert candles[0].event_timestamp_ms == minute_base
    assert candles[0].received_at_ms == second_received
    assert repo.single_append_calls == 1
    assert processor.metrics["aggregated_candle_updates"] == 1

@pytest.mark.asyncio
async def test_persisted_trade_is_not_reaggregated_after_processor_restart():
    """The durable trade ID prevents replay, even though open bars are process-local."""
    repository = MemoryRepository()
    timestamp_ms = int(time.time() * 1000)
    transaction = _trade("restart-replay-1", timestamp_ms, "100", "0.25")

    first_process = MarketDataProcessor(repository)
    first = await first_process.ingest_transactions(
        "btc_jpy", [transaction], received_at_ms=timestamp_ms
    )
    assert first.accepted == 1
    assert len(first_process.candle_aggregator.current("btc_jpy")) == 3

    # Simulate a process restart: the durable event repository survives,
    # while the new processor starts with an empty in-memory aggregator.
    restarted_process = MarketDataProcessor(repository)
    replay = await restarted_process.ingest_transactions(
        "btc_jpy", [transaction], received_at_ms=timestamp_ms
    )

    assert replay.accepted == 0
    assert replay.duplicates == 1
    assert len(repository.events) == 1
    assert restarted_process.candle_aggregator.current("btc_jpy") == []
