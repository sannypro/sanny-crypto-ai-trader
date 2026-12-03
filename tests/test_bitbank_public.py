import asyncio
import time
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
    http_client = httpx.AsyncClient(
        transport=transport,
        base_url="https://public.bitbank.cc",
    )
    return BitbankPublicClient(
        settings=Settings(bitbank_max_retries=0),
        http_client=http_client,
    ), http_client


@pytest.mark.asyncio
async def test_ticker_uses_public_endpoint_and_decimal_values():
    async def handler(request):
        assert request.url.path == "/btc_jpy/ticker"
        return httpx.Response(
            200,
            json={
                "success": 1,
                "data": {
                    "sell": "100.5",
                    "buy": "100.0",
                    "high": "110",
                    "low": "90",
                    "open": "95",
                    "last": "100.25",
                    "vol": "12.34",
                    "timestamp": 123456789,
                },
            },
        )

    client, http_client = _client_with_handler(handler)
    try:
        ticker = await client.get_ticker("BTC_JPY")
        assert ticker.pair == "btc_jpy"
        assert ticker.last == Decimal("100.25")
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_jpy_tickers_and_order_book_are_normalized():
    async def handler(request):
        if request.url.path == "/tickers_jpy":
            return httpx.Response(
                200,
                json={
                    "success": 1,
                    "data": [{
                        "pair": "btc_jpy",
                        "sell": "101",
                        "buy": "100",
                        "high": "110",
                        "low": "90",
                        "open": "95",
                        "last": "100",
                        "vol": "5",
                        "timestamp": 123,
                    }],
                },
            )
        if request.url.path == "/eth_jpy/depth":
            return httpx.Response(
                200,
                json={
                    "success": 1,
                    "data": {
                        "asks": [["102.5", "2"]],
                        "bids": [["102", "3"]],
                        "timestamp": 456,
                        "sequenceId": "9876",
                    },
                },
            )
        return httpx.Response(404)

    client, http_client = _client_with_handler(handler)
    try:
        tickers = await client.get_tickers("JPY")
        book = await client.get_depth("eth_jpy")
        assert tickers[0].pair == "btc_jpy"
        assert book.asks[0].price == Decimal("102.5")
        assert book.sequence_id == "9876"
    finally:
        await http_client.aclose()


@pytest.mark.asyncio
async def test_candlestick_parser_and_date_validation():
    async def handler(request):
        assert request.url.path == "/btc_jpy/candlestick/1min/20261203"
        return httpx.Response(
            200,
            json={
                "success": 1,
                "data": {
                    "candlestick": [{
                        "type": "1min",
                        "ohlcv": [["1", "3", "0.5", "2", "7", 12345]],
                    }],
                },
            },
        )

    client, http_client = _client_with_handler(handler)
    try:
        candles = await client.get_candlesticks("btc_jpy", "1min", "20261203")
        assert candles[0].close == Decimal("2")
        assert candles[0].timestamp == 12345
    finally:
        await http_client.aclose()

    assert normalize_candle_date("4hour", "2026") == "2026"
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
async def test_retry_on_transient_server_error():
    attempts = 0

    async def handler(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, json={"error": "temporarily unavailable"})
        return httpx.Response(
            200,
            json={
                "success": 1,
                "data": {
                    "sell": "2", "buy": "1", "high": "3", "low": "1",
                    "open": "1", "last": "2", "vol": "4", "timestamp": 10,
                },
            },
        )

    settings = Settings(bitbank_max_retries=1)
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(transport=transport, base_url="https://public.bitbank.cc")
    client = BitbankPublicClient(settings=settings, http_client=http_client, retry_backoff_seconds=0)
    try:
        result = await client.get_ticker("btc_jpy")
        assert result.last == Decimal("2")
        assert attempts == 2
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
    assert event.channel == "ticker"
    assert event.pair == "btc_jpy"
    assert event.data["last"] == "123"
    await stream.disconnect()


def test_market_api_routes_use_dependency_override():
    class FakeClient:
        async def get_ticker(self, pair):
            now_ms = int(time.time() * 1000)
            return Ticker(
                pair=pair,
                sell=Decimal("101"),
                buy=Decimal("99"),
                high=Decimal("110"),
                low=Decimal("90"),
                open=Decimal("95"),
                last=Decimal("100"),
                vol=Decimal("10"),
                timestamp=now_ms,
            )

    async def override_client():
        yield FakeClient()

    app.dependency_overrides[get_bitbank_client] = override_client
    try:
        with TestClient(app) as test_client:
            response = test_client.get("/api/v1/market/bitbank/ticker/btc_jpy")
            assert response.status_code == 200
            assert response.json()["pair"] == "btc_jpy"
            stored = test_client.get("/api/v1/market-data/events?event_type=ticker")
            assert stored.status_code == 200
            assert len(stored.json()) == 1
    finally:
        app.dependency_overrides.pop(get_bitbank_client, None)


def test_pair_normalization_rejects_path_injection():
    assert normalize_pair("BTC_JPY") == "btc_jpy"
    with pytest.raises(InvalidPairError):
        normalize_pair("../ticker")
