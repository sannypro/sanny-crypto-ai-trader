import asyncio
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from sanny_crypto.api.market import get_bitbank_client
from sanny_crypto.config import Settings
from sanny_crypto.exchange.bitbank.client import (
    BitbankAPIError,
    BitbankPublicClient,
    InvalidPairError,
    normalize_candle_date,
    normalize_pair,
)
from sanny_crypto.exchange.bitbank.models import Ticker
from sanny_crypto.exchange.bitbank.stream import BitbankPublicStream
from sanny_crypto.main import app


def _client_with_handler(handler):
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport, base_url="https://public.bitbank.cc")
    return BitbankPublicClient(settings=Settings(bitbank_max_retries=0), http_client=http_client), http_client


@pytest.mark.asyncio
async def test_ticker_uses_public_endpoint_and_decimal_values():
    async def handler(request):
        assert request.url.path == "/btc_jpy/ticker"
        return httpx.Response(200, json={"success": 1, "data": {
            "sell": "100.5", "buy": "100.0", "high": "110", "low": "90",
            "open": "95", "last": "100.25", "vol": "12.34", "timestamp": 123456789,
        }})
    client, http_client = _client_with_handler(handler)
    try:
        ticker = await client.get_ticker("BTC_JPY")
        assert ticker.pair == "btc_jpy" and ticker.last == Decimal("100.25")
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_jpy_tickers_and_order_book_are_normalized():
    async def handler(request):
        if request.url.path == "/tickers_jpy":
            return httpx.Response(200, json={"success": 1, "data": [{
                "pair": "btc_jpy", "sell": "101", "buy": "100", "high": "110",
                "low": "90", "open": "95", "last": "100", "vol": "5", "timestamp": 123,
            }, {
                "pair": "quiet_jpy", "sell": None, "buy": None, "high": "0",
                "low": "0", "open": "0", "last": "0", "vol": "0", "timestamp": 124,
            }]})
        if request.url.path == "/eth_jpy/depth":
            return httpx.Response(200, json={"success": 1, "data": {
                "asks": [["102.5", "2"]], "bids": [["102", "3"]],
                "timestamp": 456, "sequenceId": "9876", "asks_under": "0.2",
                "bids_over": "0.1", "asks_over": "4", "bids_under": "5",
            }})
        return httpx.Response(404)
    client, http_client = _client_with_handler(handler)
    try:
        tickers = await client.get_tickers("JPY")
        book = await client.get_depth("eth_jpy")
        assert tickers[0].pair == "btc_jpy"
        assert len(tickers) == 2
        assert tickers[1].pair == "quiet_jpy"
        assert tickers[1].buy is None and tickers[1].sell is None
        assert book.asks[0].price == Decimal("102.5")
        assert book.sequence_id == "9876"
        assert book.asks_under == Decimal("0.2")
        assert book.bids_over == Decimal("0.1")
        assert book.asks_over == Decimal("4")
        assert book.bids_under == Decimal("5")
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_candlestick_parser_and_date_validation():
    async def handler(request):
        assert request.url.path == "/btc_jpy/candlestick/1min/20261203"
        return httpx.Response(200, json={"success": 1, "data": {
            "candlestick": [{"type": "1min", "ohlcv": [["1", "3", "0.5", "2", "7", 12345]]}],
        }})
    client, http_client = _client_with_handler(handler)
    try:
        candles = await client.get_candlesticks("btc_jpy", "1min", "20261203")
        assert candles[0].close == Decimal("2") and candles[0].timestamp == 12345
    finally:
        await http_client.aclose()
    assert normalize_candle_date("4hour", "2026") == "2026"
    # 01:29 in Tokyo is still 16:29 on the previous UTC date.
    utc_now = datetime(2026, 12, 4, 16, 29, tzinfo=timezone.utc)
    assert normalize_candle_date(
        "1min", None, timezone_name="Asia/Tokyo", now_utc=utc_now
    ) == "20261204"
    with pytest.raises(ValueError):
        normalize_candle_date("1min", "2026")


@pytest.mark.asyncio
async def test_api_error_and_invalid_pair_are_not_silently_accepted():
    async def handler(request):
        return httpx.Response(200, json={"success": 0, "data": {"code": 10000}})
    client, http_client = _client_with_handler(handler)
    try:
        with pytest.raises(BitbankAPIError) as exc:
            await client.get_ticker("btc_jpy")
        assert exc.value.api_code == 10000
        with pytest.raises(InvalidPairError):
            await client.get_ticker("btc/jpy")
    finally:
        await http_client.aclose()



@pytest.mark.asyncio
async def test_parallel_public_requests_obey_shared_request_start_rate_limit():
    request_started_at = []

    async def handler(request):
        request_started_at.append(asyncio.get_running_loop().time())
        await asyncio.sleep(0.01)
        return httpx.Response(200, json={"success": 1, "data": {
            "sell": "2", "buy": "1", "high": "3", "low": "1",
            "open": "1", "last": "2", "vol": "4", "timestamp": 10,
        }})

    client, http_client = _client_with_handler(handler)
    try:
        await asyncio.gather(*(client.get_ticker(f"coin{i}_jpy") for i in range(5)))
        assert len(request_started_at) == 5
        gaps = [
            later - earlier
            for earlier, later in zip(request_started_at, request_started_at[1:])
        ]
        assert all(gap >= client._minimum_request_interval_seconds - 0.02 for gap in gaps)
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_retry_on_transient_server_error():
    attempts = 0
    async def handler(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, json={"error": "temporarily unavailable"})
        return httpx.Response(200, json={"success": 1, "data": {
            "sell": "2", "buy": "1", "high": "3", "low": "1",
            "open": "1", "last": "2", "vol": "4", "timestamp": 10,
        }})
    settings = Settings(bitbank_max_retries=1)
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport, base_url="https://public.bitbank.cc")
    client = BitbankPublicClient(settings=settings, http_client=http_client, retry_backoff_seconds=0)
    try:
        result = await client.get_ticker("btc_jpy")
        assert result.last == Decimal("2") and attempts == 2
    finally:
        await http_client.aclose()


class FakeSocketIO:
    def __init__(self):
        self.handlers = {}
        self.connected = False
        self.emitted = []
    def on(self, event, handler):
        self.handlers[event] = handler
    async def connect(self, *args, **kwargs):
        self.connected = True
        await self.handlers["connect"]()
    async def emit(self, event, payload):
        self.emitted.append((event, payload))
    async def disconnect(self):
        self.connected = False


@pytest.mark.asyncio
async def test_socketio_public_stream_subscribe_and_decode_event():
    fake = FakeSocketIO()
    stream = BitbankPublicStream(socket_client=fake)
    await stream.subscribe_ticker("BTC_JPY")
    await stream.connect()
    assert ("join-room", "ticker_btc_jpy") in fake.emitted
    await fake.handlers["message"]({
        "room_name": "ticker_btc_jpy",
        "message": {"pid": 1, "data": {"last": "123", "timestamp": 456}},
    })
    event = await asyncio.wait_for(stream.get_event(), timeout=1)
    assert event.channel == "ticker" and event.pair == "btc_jpy" and event.data["last"] == "123"
    await stream.disconnect()


def test_market_api_routes_use_dependency_override():
    class FakeClient:
        async def get_ticker(self, pair):
            now_ms = int(time.time() * 1000)
            return Ticker(
                pair=pair, sell=Decimal("101"), buy=Decimal("99"),
                high=Decimal("110"), low=Decimal("90"), open=Decimal("95"),
                last=Decimal("100"), vol=Decimal("10"), timestamp=now_ms,
            )
    async def override_client():
        yield FakeClient()
    app.dependency_overrides[get_bitbank_client] = override_client
    try:
        with TestClient(app) as test_client:
            response = test_client.get("/api/v1/market/bitbank/ticker/btc_jpy")
            assert response.status_code == 200 and response.json()["pair"] == "btc_jpy"
            stored = test_client.get("/api/v1/market-data/events?event_type=ticker")
            assert stored.status_code == 200 and len(stored.json()) == 1
    finally:
        app.dependency_overrides.pop(get_bitbank_client, None)


def test_pair_normalization_rejects_path_injection():
    assert normalize_pair("BTC_JPY") == "btc_jpy"
    with pytest.raises(InvalidPairError):
        normalize_pair("../ticker")



@pytest.mark.asyncio
async def test_http_error_preserves_bounded_public_diagnostics():
    async def handler(request):
        return httpx.Response(403, text="access denied by edge gateway")
    client, http_client = _client_with_handler(handler)
    try:
        with pytest.raises(BitbankAPIError) as exc:
            await client.get_ticker("btc_jpy")
        assert exc.value.status_code == 403
        assert exc.value.response_excerpt == "access denied by edge gateway"
        assert "HTTP 403" in str(exc.value)
    finally:
        await http_client.aclose()



@pytest.mark.asyncio
async def test_default_intraday_candles_merge_previous_and_current_utc_days():
    requested_paths = []
    today = datetime.now(timezone.utc).date()
    previous_date = (today - timedelta(days=1)).strftime("%Y%m%d")
    current_date = today.strftime("%Y%m%d")

    async def handler(request):
        requested_paths.append(request.url.path)
        date_text = request.url.path.rsplit("/", 1)[-1]
        timestamp = 1_700_000_000_000 if date_text == previous_date else 1_700_000_060_000
        return httpx.Response(200, json={"success": 1, "data": {
            "candlestick": [{
                "type": "1min",
                "ohlcv": [["1", "3", "0.5", "2", "7", timestamp]],
            }],
        }})

    client, http_client = _client_with_handler(handler)
    try:
        candles = await client.get_candlesticks(
            "btc_jpy", "1min", now_utc=datetime.combine(
                today, datetime.min.time(), tzinfo=timezone.utc
            ).replace(hour=3)
        )
        assert requested_paths == [
            f"/btc_jpy/candlestick/1min/{previous_date}",
            f"/btc_jpy/candlestick/1min/{current_date}",
        ]
        assert len(candles) == 2
        assert candles[0].timestamp < candles[1].timestamp
    finally:
        await http_client.aclose()



@pytest.mark.asyncio
async def test_current_utc_day_not_published_yet_uses_previous_day_history():
    requested_paths = []
    today = datetime.now(timezone.utc).date()
    previous_date = (today - timedelta(days=1)).strftime("%Y%m%d")
    current_date = today.strftime("%Y%m%d")

    async def handler(request):
        requested_paths.append(request.url.path)
        if request.url.path.endswith(current_date):
            return httpx.Response(404, json={"success": 0, "data": {"code": 10000}})
        return httpx.Response(200, json={"success": 1, "data": {
            "candlestick": [{
                "type": "1min",
                "ohlcv": [["1", "3", "0.5", "2", "7", 1_700_000_000_000]],
            }],
        }})

    client, http_client = _client_with_handler(handler)
    try:
        candles = await client.get_candlesticks(
            "btc_jpy", "1min", now_utc=datetime.combine(
                today, datetime.min.time(), tzinfo=timezone.utc
            ).replace(hour=3)
        )
        assert requested_paths == [
            f"/btc_jpy/candlestick/1min/{previous_date}",
            f"/btc_jpy/candlestick/1min/{current_date}",
        ]
        assert len(candles) == 1
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_intraday_candles_skip_previous_day_when_lookback_does_not_cross_utc_midnight():
    requested_paths = []
    now_utc = datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc)

    async def handler(request):
        requested_paths.append(request.url.path)
        return httpx.Response(200, json={"success": 1, "data": {
            "candlestick": [{
                "type": "1min",
                "ohlcv": [["1", "3", "0.5", "2", "7", 1_700_000_060_000]],
            }],
        }})

    client, http_client = _client_with_handler(handler)
    try:
        await client.get_candlesticks(
            "btc_jpy", "1min", lookback_seconds=14_400, now_utc=now_utc
        )
        assert requested_paths == [
            "/btc_jpy/candlestick/1min/20261206",
        ]
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_intraday_candles_fetch_previous_day_when_lookback_crosses_utc_midnight():
    requested_paths = []
    now_utc = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)

    async def handler(request):
        requested_paths.append(request.url.path)
        return httpx.Response(200, json={"success": 1, "data": {
            "candlestick": [{
                "type": "1min",
                "ohlcv": [["1", "3", "0.5", "2", "7", 1_700_000_060_000]],
            }],
        }})

    client, http_client = _client_with_handler(handler)
    try:
        await client.get_candlesticks(
            "btc_jpy", "1min", lookback_seconds=14_400, now_utc=now_utc
        )
        assert requested_paths == [
            "/btc_jpy/candlestick/1min/20261205",
            "/btc_jpy/candlestick/1min/20261206",
        ]
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_priority_request_can_enter_while_low_priority_slots_are_full():
    low_started = asyncio.Event()
    release_low = asyncio.Event()
    priority_started = asyncio.Event()
    active_low = 0

    async def handler(request):
        nonlocal active_low
        if request.url.path.startswith("/low"):
            active_low += 1
            if active_low == 2:
                low_started.set()
            await release_low.wait()
            active_low -= 1
        else:
            priority_started.set()
        return httpx.Response(200, json={"success": 1, "data": {}})

    client, http_client = _client_with_handler(handler)
    client._minimum_request_interval_seconds = 0
    low_tasks = [
        asyncio.create_task(client._rate_limited_get(f"/low-{index}"))
        for index in range(3)
    ]
    try:
        await asyncio.wait_for(low_started.wait(), timeout=1)
        await asyncio.wait_for(
            client._rate_limited_get("/priority-fast-candle", priority=True),
            timeout=1,
        )
        assert priority_started.is_set()
        assert active_low == 2
    finally:
        release_low.set()
        await asyncio.gather(*low_tasks)
        await http_client.aclose()



@pytest.mark.asyncio
async def test_transaction_queue_overflow_drops_oldest_and_exposes_loss_metrics():
    fake = FakeSocketIO()
    stream = BitbankPublicStream(socket_client=fake, queue_maxsize=2)

    def payload(transaction_id):
        return {
            "room_name": "transactions_btc_jpy",
            "message": {"data": {"transactions": [{
                "transaction_id": transaction_id,
                "executed_at": 1_700_000_000_000 + transaction_id,
            }]}},
        }

    await fake.handlers["message"](payload(1))
    await fake.handlers["message"](payload(2))
    await fake.handlers["message"](payload(3))

    assert stream.transaction_queue_size == 2
    assert stream.dropped_transaction_messages == 1
    assert stream.dropped_messages == 1
    metrics = stream.drain_queue_metrics_window()
    assert metrics["transactions_raw_received"] == 3
    assert metrics["transactions_queue_added"] == 3
    assert metrics["transactions_dropped"] == 1
    assert metrics["transactions_queue_high_water"] == 2

    first = await stream.get_event()
    second = await stream.get_event()
    assert first.data["transactions"][0]["transaction_id"] == 2
    assert second.data["transactions"][0]["transaction_id"] == 3
    assert stream.transaction_queue_size == 0


@pytest.mark.asyncio
async def test_transaction_batch_preserves_fifo_and_serves_ticker_after_burst():
    fake = FakeSocketIO()
    stream = BitbankPublicStream(socket_client=fake, queue_maxsize=8)

    def transaction_event(transaction_id):
        return {
            "room_name": "transactions_btc_jpy",
            "message": {"data": {"transactions": [{
                "transaction_id": transaction_id,
                "executed_at": 1_700_000_000_000 + transaction_id,
            }]}},
        }

    await fake.handlers["message"](transaction_event(1))
    await fake.handlers["message"](transaction_event(2))
    await fake.handlers["message"]({
        "room_name": "ticker_btc_jpy",
        "message": {"data": {"timestamp": 1_700_000_000_003}},
    })
    for transaction_id in range(3, 8):
        await fake.handlers["message"](transaction_event(transaction_id))

    first_batch = await stream.get_event_batch()
    assert [
        item.data["transactions"][0]["transaction_id"] for item in first_batch
    ] == [1, 2, 3, 4]
    ticker = await stream.get_event()
    assert ticker.channel == "ticker"
    second_batch = await stream.get_event_batch()
    assert [
        item.data["transactions"][0]["transaction_id"] for item in second_batch
    ] == [5, 6, 7]
