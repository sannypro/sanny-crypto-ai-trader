import logging

from sanny_crypto.exchange.bitbank.stream import PublicStreamEvent
from sanny_crypto.market_data.stream_worker import BitbankStreamIngestor


class FakeStream:
    queue_size = 3
    dropped_messages = 2


def test_stream_health_tracks_per_channel_pair_receive_and_exchange_age(caplog):
    worker = object.__new__(BitbankStreamIngestor)
    worker.connected = True
    worker.reconnect_count = 1
    from collections import Counter
    worker.events_received = Counter()
    worker.last_event_received_at_ms = {}
    worker.last_event_timestamp_ms = {}
    worker.ingest_failures = Counter()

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
    assert "dropped_messages=2" in message
    assert "ticker_pairs=1" in message
    assert "ticker_events=1" in message
    assert "transaction_pairs=1" in message
    assert "transaction_events=1" in message
    assert "ingest_failures=0" in message
