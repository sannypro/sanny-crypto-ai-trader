import asyncio

import pytest
import logging
from types import SimpleNamespace
from collections import Counter

from sanny_crypto.exchange.bitbank.stream import PublicStreamEvent
from sanny_crypto.market_data.stream_worker import BitbankStreamIngestor


class FakeStream:
    queue_size = 3
    ticker_queue_size = 1
    transaction_queue_size = 2
    dropped_messages = 2

    def drain_queue_metrics_window(self):
        return {
            "ticker_raw_received": 1,
            "ticker_queue_added": 1,
            "ticker_dequeued": 1,
            "ticker_queue_high_water": 1,
            "ticker_oldest_pending_age_ms": 25,
            "transactions_raw_received": 3,
            "transactions_queue_added": 3,
            "transactions_dequeued": 2,
            "transactions_dropped": 1,
            "transactions_queue_high_water": 2,
            "transactions_oldest_pending_age_ms": 250,
        }


def test_stream_health_tracks_per_channel_pair_receive_and_exchange_age(caplog):
    worker = object.__new__(BitbankStreamIngestor)
    worker.connected = True
    class FakeProcessor:
        metrics = {
            "stream_ticker_lock_wait_count": 2,
            "stream_ticker_lock_wait_total_ms": 40,
            "stream_ticker_lock_wait_max_ms": 30,
            "stream_ticker_repository_write_count": 2,
            "stream_ticker_repository_write_total_ms": 80,
            "stream_ticker_repository_write_max_ms": 50,
            "stream_transaction_lock_wait_count": 1,
            "stream_transaction_lock_wait_total_ms": 15,
            "stream_transaction_lock_wait_max_ms": 15,
            "stream_transaction_repository_write_count": 1,
            "stream_transaction_repository_write_total_ms": 90,
            "stream_transaction_repository_write_max_ms": 90,
        }
        window = {
            "stream_ticker_lock_wait_count": 2,
            "stream_ticker_lock_wait_total_ms": 50,
            "stream_ticker_lock_wait_max_ms": 35,
            "stream_ticker_repository_write_count": 2,
            "stream_ticker_repository_write_total_ms": 70,
            "stream_ticker_repository_write_max_ms": 45,
            "stream_transaction_lock_wait_count": 1,
            "stream_transaction_lock_wait_total_ms": 20,
            "stream_transaction_lock_wait_max_ms": 20,
            "stream_transaction_repository_write_count": 1,
            "stream_transaction_repository_write_total_ms": 60,
            "stream_transaction_repository_write_max_ms": 60,
        }

        def drain_stream_timing_window(self):
            snapshot = dict(self.window)
            self.window.clear()
            return snapshot

    worker.processor = FakeProcessor()
    worker.reconnect_count = 1
    worker.events_received = Counter()
    worker.last_event_received_at_ms = {}
    worker.last_event_timestamp_ms = {}
    worker.ingest_failures = Counter()
    worker.events_processed = Counter({"ticker": 4, "transactions": 7})
    worker.processing_duration_ms_total = Counter({"ticker": 120, "transactions": 350})
    worker.processing_duration_ms_max = Counter({"ticker": 60, "transactions": 100})
    worker._service_window = Counter()

    worker._record_event(PublicStreamEvent(
        room_name="ticker_btc_jpy",
        channel="ticker",
        pair="btc_jpy",
        data={"timestamp": 1_700_000_000_000},
        received_at_ms=1_700_000_005_000,
    ))
    transaction_event = PublicStreamEvent(
        room_name="transactions_btc_jpy",
        channel="transactions",
        pair="btc_jpy",
        data={"transactions": [
            {"executed_at": 1_700_000_004_000},
            {"executed_at": 1_700_000_004_100},
        ]},
        received_at_ms=1_700_000_005_500,
    )
    worker._record_event(transaction_event)
    worker._record_service_dequeue(
        transaction_event, now_ms=1_700_000_006_000
    )
    worker._record_service_dequeue(
        PublicStreamEvent(
            room_name="transactions_btc_jpy",
            channel="transactions",
            pair="btc_jpy",
            data={"transactions": [{"executed_at": 1_700_000_004_200}]},
            received_at_ms=1_700_000_005_800,
        ),
        now_ms=1_700_000_006_000,
    )
    worker._record_service_dequeue(
        PublicStreamEvent(
            room_name="ticker_btc_jpy",
            channel="ticker",
            pair="btc_jpy",
            data={"timestamp": 1_700_000_000_000},
            received_at_ms=1_700_000_005_000,
        ),
        now_ms=1_700_000_006_000,
    )
    worker._record_service_processing_duration("transactions", 2_500)
    worker._record_service_processing_duration("ticker", 900)

    with caplog.at_level(logging.INFO):
        worker._log_health(FakeStream())

    message = next(record.message for record in caplog.records if "Bitbank public stream health:" in record.message)
    assert "connected=True" in message
    assert "reconnects=1" in message
    assert "queue_size=3" in message
    assert "ticker_queue_size=1" in message
    assert "transaction_queue_size=2" in message
    assert "dropped_messages=2" in message
    assert "ticker_pairs=1" in message
    assert "ticker_events=1" in message
    assert "transaction_pairs=1" in message
    assert "transaction_events=1" in message
    assert "processed_ticker_events=4" in message
    assert "processed_transaction_events=7" in message
    assert "ticker_ingest_ms_avg=30" in message
    assert "ticker_ingest_ms_max=60" in message
    assert "transaction_ingest_ms_avg=50" in message
    assert "transaction_ingest_ms_max=100" in message
    assert "ticker_lock_wait_ms_avg=20" in message
    assert "ticker_lock_wait_ms_max=30" in message
    assert "ticker_repository_write_ms_avg=40" in message
    assert "ticker_repository_write_ms_max=50" in message
    assert "transaction_lock_wait_ms_avg=15" in message
    assert "transaction_repository_write_ms_avg=90" in message
    assert "ticker_lock_wait_window_samples=2" in message
    assert "ticker_lock_wait_window_ms_avg=25" in message
    assert "ticker_lock_wait_window_ms_max=35" in message
    assert "ticker_repository_write_window_samples=2" in message
    assert "ticker_repository_write_window_ms_avg=35" in message
    assert "transaction_lock_wait_window_samples=1" in message
    assert "transaction_lock_wait_window_ms_avg=20" in message
    assert "transaction_repository_write_window_samples=1" in message
    assert "transaction_repository_write_window_ms_avg=60" in message
    assert "ingest_failures=0" in message

    throughput = next(
        record.message for record in caplog.records
        if "Bitbank stream throughput window:" in record.message
    )
    assert "ticker_arrived_window=1" in throughput
    assert "ticker_processed_window=4" in throughput
    assert "transactions_arrived_window=1" in throughput
    assert "transactions_processed_window=7" in throughput
    assert "ticker_queue_start=1" in throughput
    assert "ticker_queue_end=1" in throughput
    repository_timing = next(
        record.message for record in caplog.records
        if "Bitbank repository write window:" in record.message
    )
    assert "repository_sql_execute_samples=0" in repository_timing
    assert "repository_transaction_begin_samples=0" in repository_timing
    assert "repository_connection_release_samples=0" in repository_timing

    pool_timing = next(
        record.message for record in caplog.records
        if "Bitbank database pool window:" in record.message
    )
    assert "pool_connect_samples=0" in pool_timing
    assert "pool_checkout_samples=0" in pool_timing
    assert "pool_connection_age_samples=0" in pool_timing

    read_timing = next(
        record.message for record in caplog.records
        if "Bitbank database read window:" in record.message
    )
    assert "list_events_samples=0" in read_timing
    assert "list_events_rows=0" in read_timing
    assert "list_events_errors=0" in read_timing
    assert "list_events_timeouts=0" in read_timing
    assert "list_events_connection_acquire_samples=0" in read_timing
    assert "list_events_statement_execute_samples=0" in read_timing
    assert "list_events_result_materialize_samples=0" in read_timing
    assert "list_events_connection_release_samples=0" in read_timing

    queue_timing = next(
        record.message for record in caplog.records
        if "Bitbank stream queue window:" in record.message
    )
    assert "ticker_raw_received=1" in queue_timing
    assert "ticker_queue_added=1" in queue_timing
    assert "ticker_dequeued=1" in queue_timing
    assert "ticker_queue_high_water=1" in queue_timing
    assert "ticker_oldest_pending_age_ms=25" in queue_timing
    assert "transactions_raw_received=3" in queue_timing
    assert "transactions_queue_added=3" in queue_timing
    assert "transactions_dequeued=2" in queue_timing
    assert "transactions_dropped=1" in queue_timing
    assert "transactions_queue_high_water=2" in queue_timing
    assert "transactions_oldest_pending_age_ms=250" in queue_timing

    service_timing = next(
        record.message for record in caplog.records
        if "Bitbank stream service window:" in record.message
    )
    assert "transactions_queue_wait_samples=2" in service_timing
    assert "transactions_queue_wait_ms_avg=350" in service_timing
    assert "transactions_queue_wait_ms_max=500" in service_timing
    assert "transactions_processing_samples=1" in service_timing
    assert "transactions_processing_ms_avg=2500" in service_timing
    assert "transactions_trade_records_total=3" in service_timing
    assert "transactions_trade_records_per_envelope_avg=1.50" in service_timing
    assert "transactions_trade_records_per_envelope_max=2" in service_timing
    assert "transactions_empty_envelopes=0" in service_timing
    assert "transactions_invalid_envelopes=0" in service_timing
    assert "transactions_ingest_accepted=0" in service_timing
    assert "transactions_ingest_failures=0" in service_timing
    assert "ticker_queue_wait_ms_avg=1000" in service_timing
    assert "ticker_processing_ms_avg=900" in service_timing

    worker._record_ingest_outcomes(
        "transactions",
        type("Summary", (), {
            "accepted": 4,
            "duplicates": 2,
            "stale": 1,
            "future_timestamp": 3,
            "out_of_order": 5,
        })(),
    )
    worker._record_service_dequeue(
        PublicStreamEvent(
            room_name="transactions_btc_jpy",
            channel="transactions",
            pair="btc_jpy",
            data={"transactions": []},
            received_at_ms=1_700_000_006_000,
        ),
        now_ms=1_700_000_006_000,
    )
    worker._record_service_dequeue(
        PublicStreamEvent(
            room_name="transactions_btc_jpy",
            channel="transactions",
            pair="btc_jpy",
            data={"transactions": "invalid"},
            received_at_ms=1_700_000_006_000,
        ),
        now_ms=1_700_000_005_000,
    )
    assert worker._service_window["transactions_ingest_accepted"] == 4
    assert worker._service_window["transactions_ingest_duplicates"] == 2
    assert worker._service_window["transactions_ingest_stale"] == 1
    assert worker._service_window["transactions_ingest_future_timestamp"] == 3
    assert worker._service_window["transactions_ingest_out_of_order"] == 5
    assert worker._service_window["transactions_empty_envelopes"] == 1
    assert worker._service_window["transactions_invalid_envelopes"] == 1
    assert worker._service_window["transactions_queue_wait_count"] == 2
    assert worker._service_window["transactions_queue_wait_total_ms"] == 0
    assert worker._service_window["transactions_queue_wait_max_ms"] == 0

    with caplog.at_level(logging.INFO):
        worker._log_health(FakeStream())

    messages = [
        record.message for record in caplog.records
        if "Bitbank public stream health:" in record.message
    ]
    assert "ticker_lock_wait_window_samples=0" in messages[-1]
    assert "ticker_lock_wait_window_ms_avg=0" in messages[-1]
    assert "transaction_repository_write_window_samples=0" in messages[-1]


def test_worker_drains_pending_events_after_shutdown_cancellation():
    async def scenario():
        events = [
            PublicStreamEvent(
                room_name="transactions_btc_jpy",
                channel="transactions",
                pair="btc_jpy",
                data={"transactions": [{"executed_at": 1_700_000_000_000 + index}]},
                received_at_ms=1_700_000_000_100 + index,
            )
            for index in range(4)
        ]

        class DrainStream:
            connected = False

            def __init__(self):
                self.pending = list(events)
                self.initial_batch_returned = False

            @property
            def queue_size(self):
                return len(self.pending)

            async def subscribe_ticker(self, _pair):
                return None

            async def subscribe_transactions(self, _pair):
                return None

            async def connect(self):
                self.connected = True

            async def get_event_batch(self):
                if not self.connected:
                    batch = self.pending[:]
                    self.pending.clear()
                    return batch
                if not self.initial_batch_returned:
                    self.initial_batch_returned = True
                    batch = self.pending[:2]
                    del self.pending[:2]
                    return batch
                await asyncio.Event().wait()

            async def disconnect(self):
                self.connected = False

        class DrainProcessor:
            metrics = {}

            def __init__(self):
                self.processed = []
                self.first_batch_done = asyncio.Event()

            async def ingest_transaction_events(self, batch):
                self.processed.extend(batch)
                self.first_batch_done.set()
                return SimpleNamespace(
                    accepted=len(batch),
                    duplicates=0,
                    stale=0,
                    future_timestamp=0,
                    out_of_order=0,
                )

        stream = DrainStream()
        processor = DrainProcessor()
        worker = BitbankStreamIngestor(
            SimpleNamespace(bitbank_stream_url="https://stream.bitbank.cc"),
            processor,
            stream_factory=lambda _url: stream,
            shutdown_drain_timeout_seconds=2,
        )
        task = asyncio.create_task(worker.run(["btc_jpy"]))
        await asyncio.wait_for(processor.first_batch_done.wait(), timeout=1)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert len(processor.processed) == 4
        assert worker.events_processed["transactions"] == 4
        assert worker.shutdown_drained_events == 2
        assert stream.queue_size == 0
        assert stream.connected is False

    asyncio.run(scenario())


def test_worker_processes_transaction_envelopes_as_one_bounded_batch():
    async def scenario():
        events = [
            PublicStreamEvent(
                room_name="transactions_btc_jpy",
                channel="transactions",
                pair="btc_jpy",
                data={"transactions": [{"executed_at": 1_700_000_000_000}]},
                received_at_ms=1_700_000_000_100,
            ),
            PublicStreamEvent(
                room_name="transactions_eth_jpy",
                channel="transactions",
                pair="eth_jpy",
                data={"transactions": [
                    {"executed_at": 1_700_000_000_200},
                    {"executed_at": 1_700_000_000_300},
                ]},
                received_at_ms=1_700_000_000_400,
            ),
        ]

        class BatchStream:
            connected = False

            def __init__(self):
                self.calls = 0

            async def subscribe_ticker(self, _pair):
                return None

            async def subscribe_transactions(self, _pair):
                return None

            async def connect(self):
                self.connected = True

            async def get_event_batch(self):
                self.calls += 1
                if self.calls == 1:
                    return events
                raise asyncio.CancelledError

            async def disconnect(self):
                self.connected = False

        class BatchProcessor:
            metrics = {}

            async def ingest_transaction_events(self, batch):
                assert batch == events
                return SimpleNamespace(
                    accepted=3,
                    duplicates=0,
                    stale=0,
                    future_timestamp=0,
                    out_of_order=0,
                )

        stream = BatchStream()
        processor = BatchProcessor()
        worker = BitbankStreamIngestor(
            SimpleNamespace(bitbank_stream_url="https://stream.bitbank.cc"),
            processor,
            stream_factory=lambda _url: stream,
        )

        try:
            await worker.run(["btc_jpy", "eth_jpy"])
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("worker should stop when the fake stream is cancelled")

        assert worker.events_processed["transactions"] == 2
        assert worker.ingest_failures["transactions"] == 0
        assert worker._service_window["transactions_queue_wait_count"] == 2
        assert worker._service_window["transactions_trade_records_total"] == 3
        assert worker._service_window["transactions_ingest_accepted"] == 3
        assert worker._service_window["transactions_processing_count"] == 2
        assert worker._service_window["transactions_batch_count"] == 1
        assert worker._service_window["transactions_batch_envelopes_total"] == 2
        assert stream.connected is False

    asyncio.run(scenario())
