import asyncio

import pytest

from sanny_crypto.exchange.bitbank.stream import BitbankPublicStream


class FakeSocketClient:
    def on(self, *_args, **_kwargs):
        return None


def message(channel: str, pair: str, value: int) -> dict:
    return {
        "room_name": f"{channel}_{pair}",
        "message": {"data": {"value": value}},
    }


def test_ticker_snapshots_coalesce_to_latest_value_per_pair():
    async def scenario():
        stream = BitbankPublicStream(socket_client=FakeSocketClient(), queue_maxsize=4)
        for value in range(100):
            await stream._handle_message(message("ticker", "btc_jpy", value))

        assert stream.queue_size == 1
        assert stream.coalesced_ticker_messages == 99
        assert stream.dropped_transaction_messages == 0
        event = await stream.get_event()
        assert event.channel == "ticker"
        assert event.data["value"] == 99

    asyncio.run(scenario())


def test_ticker_flood_does_not_evict_pending_transactions():
    async def scenario():
        stream = BitbankPublicStream(socket_client=FakeSocketClient(), queue_maxsize=4)
        await stream._handle_message(message("transactions", "btc_jpy", 7))
        for value in range(100):
            await stream._handle_message(message("ticker", "btc_jpy", value))

        event = await stream.get_event()
        assert event.channel == "transactions"
        assert event.data["value"] == 7
        assert stream.dropped_transaction_messages == 0
        ticker = await stream.get_event()
        assert ticker.channel == "ticker"
        assert ticker.data["value"] == 99

    asyncio.run(scenario())


def test_transaction_queue_overflow_is_separately_counted():
    async def scenario():
        stream = BitbankPublicStream(socket_client=FakeSocketClient(), queue_maxsize=2)
        for value in range(3):
            await stream._handle_message(message("transactions", "btc_jpy", value))

        assert stream.dropped_transaction_messages == 1
        assert stream.dropped_ticker_messages == 0
        assert stream.dropped_messages == 1
        assert (await stream.get_event()).data["value"] == 1
        assert (await stream.get_event()).data["value"] == 2

    asyncio.run(scenario())


def test_ticker_gets_service_after_bounded_transaction_burst():
    async def scenario():
        stream = BitbankPublicStream(socket_client=FakeSocketClient(), queue_maxsize=40)
        for value in range(5):
            await stream._handle_message(message("transactions", "btc_jpy", value))
        await stream._handle_message(message("ticker", "btc_jpy", 500))

        for expected in range(stream.TRANSACTION_BURST_LIMIT):
            event = await stream.get_event()
            assert event.channel == "transactions"
            assert event.data["value"] == expected

        ticker = await stream.get_event()
        assert ticker.channel == "ticker"
        assert ticker.data["value"] == 500

    asyncio.run(scenario())



def test_stream_queue_window_tracks_raw_enqueue_dequeue_and_backlog_age():
    async def scenario():
        stream = BitbankPublicStream(socket_client=FakeSocketClient(), queue_maxsize=2)
        for value in range(3):
            await stream._handle_message(message("transactions", "btc_jpy", value))
        for value in range(3):
            await stream._handle_message(message("ticker", "btc_jpy", value))

        before_dequeue = stream.drain_queue_metrics_window()
        assert before_dequeue["transactions_raw_received"] == 3
        assert before_dequeue["transactions_queue_added"] == 3
        assert before_dequeue["transactions_dropped"] == 1
        assert before_dequeue["transactions_queue_high_water"] == 2
        assert before_dequeue["ticker_raw_received"] == 3
        assert before_dequeue["ticker_queue_added"] == 1
        assert before_dequeue["ticker_coalesced"] == 2
        assert before_dequeue["ticker_queue_high_water"] == 1
        assert before_dequeue["transactions_oldest_pending_age_ms"] >= 0
        assert before_dequeue["ticker_oldest_pending_age_ms"] >= 0

        await stream.get_event()
        await stream.get_event()
        await stream.get_event()
        after_dequeue = stream.drain_queue_metrics_window()
        assert after_dequeue["transactions_dequeued"] == 2
        assert after_dequeue["ticker_dequeued"] == 1
        assert after_dequeue["transactions_queue_high_water"] == 2
        assert after_dequeue["ticker_queue_high_water"] == 1
        assert stream.drain_queue_metrics_window()["transactions_queue_high_water"] == 0

    asyncio.run(scenario())


def test_transaction_batch_drains_fifo_up_to_fairness_budget_then_serves_ticker():
    async def scenario():
        stream = BitbankPublicStream(socket_client=FakeSocketClient(), queue_maxsize=10)
        for value in range(5):
            await stream._handle_message(message("transactions", "btc_jpy", value))
        await stream._handle_message(message("ticker", "btc_jpy", 500))

        batch = await stream.get_event_batch()
        assert [event.data["value"] for event in batch] == [0, 1, 2, 3]
        assert all(event.channel == "transactions" for event in batch)
        assert stream.transaction_queue_size == 1
        assert stream.ticker_queue_size == 1

        ticker = await stream.get_event()
        assert ticker.channel == "ticker"
        assert ticker.data["value"] == 500

        remaining = await stream.get_event()
        assert remaining.channel == "transactions"
        assert remaining.data["value"] == 4

        metrics = stream.drain_queue_metrics_window()
        assert metrics["transactions_dequeued"] == 5
        assert metrics["ticker_dequeued"] == 1

    asyncio.run(scenario())


def test_transaction_batch_limit_is_bounded_and_validated():
    async def scenario():
        stream = BitbankPublicStream(socket_client=FakeSocketClient(), queue_maxsize=10)
        for value in range(5):
            await stream._handle_message(message("transactions", "btc_jpy", value))

        batch = await stream.get_event_batch(max_transaction_events=2)
        assert [event.data["value"] for event in batch] == [0, 1]
        assert stream.transaction_queue_size == 3

        with pytest.raises(ValueError, match="at least 1"):
            await stream.get_event_batch(max_transaction_events=0)

    asyncio.run(scenario())
