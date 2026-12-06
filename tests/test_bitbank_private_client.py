import hashlib
import hmac

import httpx
import pytest

from sanny_crypto.exchange.bitbank.private_client import BitbankReadOnlyClient


@pytest.mark.asyncio
async def test_assets_request_is_signed_and_returns_only_nonzero_balances():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["key"] = request.headers["ACCESS-KEY"]
        nonce = request.headers["ACCESS-NONCE"]
        expected = hmac.new(b"secret", f"{nonce}/v1/user/assets".encode(), hashlib.sha256).hexdigest()
        assert request.headers["ACCESS-SIGNATURE"] == expected
        return httpx.Response(200, json={"success": 1, "data": {"assets": [
            {"asset": "jpy", "free_amount": "1000", "locked_amount": "0", "onhand_amount": "1000"},
            {"asset": "btc", "free_amount": "0.1", "locked_amount": "0.02", "onhand_amount": "0.12"},
            {"asset": "eth", "free_amount": "0", "locked_amount": "0", "onhand_amount": "0"},
        ]}})

    http = httpx.AsyncClient(base_url="https://api.bitbank.cc/v1", transport=httpx.MockTransport(handler))
    client = BitbankReadOnlyClient("key", "secret", http_client=http)
    assets = await client.get_assets()
    assert seen == {"path": "/v1/user/assets", "key": "key"}
    assert [item["asset"] for item in assets] == ["btc", "jpy"]
    assert assets[0]["total_amount"] == "0.12"
    await http.aclose()


@pytest.mark.asyncio
async def test_assets_rejects_exchange_auth_failure_without_leaking_secrets():
    http = httpx.AsyncClient(
        base_url="https://api.bitbank.cc/v1",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"success": 0, "data": {"code": 20001}})),
    )
    client = BitbankReadOnlyClient("private-key", "private-secret", http_client=http)
    with pytest.raises(RuntimeError, match="20001") as error:
        await client.get_assets()
    assert "private-key" not in str(error.value)
    assert "private-secret" not in str(error.value)
    await http.aclose()


def test_private_api_nonces_are_unique_and_monotonic_under_concurrency():
    from concurrent.futures import ThreadPoolExecutor

    client = BitbankReadOnlyClient("key", "secret")
    try:
        with ThreadPoolExecutor(max_workers=24) as pool:
            headers = list(pool.map(lambda _: client._headers("/v1/user/assets"), range(500)))
        nonces = [int(item["ACCESS-NONCE"]) for item in headers]
        assert len(nonces) == len(set(nonces))
        assert nonces == sorted(nonces)
    finally:
        import asyncio
        asyncio.run(client.aclose())
