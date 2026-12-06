from decimal import Decimal
from types import SimpleNamespace

import pytest

from sanny_crypto.api.bitbank_account import get_bitbank_account_assets
from sanny_crypto.exchange.bitbank.client import BitbankAPIError


class FakePrivateClient:
    async def get_assets(self):
        return [
            {"asset": "btc", "free_amount": "0.1", "locked_amount": "0.02", "total_amount": "0.12"},
            {"asset": "jpy", "free_amount": "1000", "locked_amount": "0", "total_amount": "1000"},
        ]


class FakePublicClient:
    async def get_ticker(self, pair):
        assert pair == "btc_jpy"
        return SimpleNamespace(last=Decimal("15000000"))


@pytest.mark.asyncio
async def test_account_endpoint_keeps_private_balances_separate_and_adds_public_jpy_marks():
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                bitbank_private_client=FakePrivateClient(),
                bitbank_public_client=FakePublicClient(),
            )
        )
    )

    response = await get_bitbank_account_assets(request)

    assert response["source"] == "bitbank_private_read_only"
    assert response["read_only"] is True
    assert response["live_trading_enabled"] is False
    assets = {item["asset"]: item for item in response["assets"]}
    assert assets["btc"]["jpy_price"] == "15000000"
    assert assets["btc"]["jpy_value"] == "1800000.00"
    assert assets["jpy"]["jpy_price"] == "1"
    assert assets["jpy"]["jpy_value"] == "1000"


@pytest.mark.asyncio
async def test_account_endpoint_marks_unsupported_public_pairs_unpriced():
    class Private:
        async def get_assets(self):
            return [{"asset": "unknown", "free_amount": "2", "locked_amount": "0", "total_amount": "2"}]

    class Public:
        async def get_ticker(self, pair):
            raise BitbankAPIError("pair not available")

    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                bitbank_private_client=Private(),
                bitbank_public_client=Public(),
            )
        )
    )
    response = await get_bitbank_account_assets(request)
    assert response["assets"][0]["jpy_price"] is None
    assert response["assets"][0]["jpy_value"] is None


@pytest.mark.asyncio
async def test_account_endpoint_fails_closed_when_private_credentials_are_not_configured():
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(bitbank_private_client=None)))
    with pytest.raises(Exception) as error:
        await get_bitbank_account_assets(request)
    assert getattr(error.value, "status_code", None) == 503
