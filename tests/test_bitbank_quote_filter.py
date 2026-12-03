import httpx
import pytest

from sanny_crypto.config import Settings
from sanny_crypto.exchange.bitbank.client import BitbankPublicClient


@pytest.mark.asyncio
async def test_tickers_filters_by_requested_quote_currency():
    async def handler(request):
        assert request.url.path == "/tickers"
        return httpx.Response(
            200,
            json={
                "success": 1,
                "data": [
                    {
                        "pair": "btc_jpy", "sell": "101", "buy": "100",
                        "high": "110", "low": "90", "open": "95",
                        "last": "100", "vol": "5", "timestamp": 123,
                    },
                    {
                        "pair": "xrp_btc", "sell": "0.00001", "buy": "0.000009",
                        "high": "0.00002", "low": "0.000008", "open": "0.00001",
                        "last": "0.0000095", "vol": "500", "timestamp": 124,
                    },
                ],
            },
        )

    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://public.bitbank.cc",
    )
    client = BitbankPublicClient(settings=Settings(bitbank_max_retries=0), http_client=http)
    try:
        tickers = await client.get_tickers("BTC")
        assert [ticker.pair for ticker in tickers] == ["xrp_btc"]
    finally:
        await http.aclose()
