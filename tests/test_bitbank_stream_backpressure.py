import asyncio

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
        for value in range(33):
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
