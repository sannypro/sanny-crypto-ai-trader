import httpx
import pytest

from sanny_crypto.exchange.bitbank.catalog import BitbankMarketCatalogClient


@pytest.mark.asyncio
async def test_bitbank_public_pair_catalog_and_status_are_loaded_without_auth():
    async def handler(request):
        assert "ACCESS-KEY" not in request.headers
        if request.url.path == "/v1/spot/pairs":
            return httpx.Response(200, json={
                "success": 1,
                "data": {"pairs": [{
                    "name": "atom_jpy", "base_asset": "atom", "quote_asset": "jpy",
                    "maker_fee_rate_quote": "0.0012", "taker_fee_rate_quote": "0.0012",
                    "unit_amount": "0.01", "is_enabled": True,
                    "stop_order": False, "stop_order_and_cancel": False,
                    "stop_buy_order": False, "stop_sell_order": False,
                }]},
            })
        assert request.url.path == "/v1/spot/status"
        return httpx.Response(200, json={
            "success": 1, "data": {"statuses": [{"pair": "atom_jpy", "status": "NORMAL", "min_amount": "0.01"}]},
        })

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.bitbank.cc/v1/")
    client = BitbankMarketCatalogClient(http_client=http)
    try:
        pairs, statuses = await client.get_pairs(), await client.get_statuses()
        assert pairs[0].name == "atom_jpy"
        assert pairs[0].taker_fee_rate_quote is not None
        assert statuses[0].status == "NORMAL"
    finally:
        await http.aclose()


@pytest.mark.asyncio
async def test_catalog_rejects_malformed_response():
    async def handler(request):
        return httpx.Response(200, json={"success": 1, "data": {}})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.bitbank.cc/v1/")
    client = BitbankMarketCatalogClient(http_client=http)
    try:
        with pytest.raises(Exception, match="pairs list"):
            await client.get_pairs()
    finally:
        await http.aclose()
