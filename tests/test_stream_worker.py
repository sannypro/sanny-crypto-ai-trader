import logging

from sanny_crypto.exchange.bitbank.stream import PublicStreamEvent
from sanny_crypto.market_data.stream_worker import BitbankStreamIngestor


class FakeStream:
    queue_size = 3
    ticker_queue_size = 1
    transaction_queue_size = 2
    dropped_messages = 2


def test_stream_health_tracks_per_channel_pair_receive_and_exchange_age(caplog):
    worker = object.__new__(BitbankStreamIngestor)
    worker.connected = True
    worker.processor = type("FakeProcessor", (), {"metrics": {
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
    }})()
    worker.reconnect_count = 1
    from collections import Counter
    worker.events_received = Counter()
    worker.last_event_received_at_ms = {}
    worker.last_event_timestamp_ms = {}
    worker.ingest_failures = Counter()
    worker.events_processed = Counter({"ticker": 4, "transactions": 7})
    worker.processing_duration_ms_total = Counter({"ticker": 120, "transactions": 350})
    worker.processing_duration_ms_max = Counter({"ticker": 60, "transactions": 100})

    worker._record_event(PublicStreamEvent(
        room_name="ticker_btc_jpy",
        channel="ticker",
        pair="btc_jpy",
        data={"timestamp": 1_700_000_000_000},
        received_at_ms=1_700_000_005_000,
    ))
    worker._record_event(PublicStreamEvent(
        room_name="transactions_btc_jpy",
        channel="transactions",
        pair="btc_jpy",
        data={"transactions": [{"executed_at": 1_700_000_004_000}]},
        received_at_ms=1_700_000_005_500,
    ))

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
    assert "ingest_failures=0" in message
