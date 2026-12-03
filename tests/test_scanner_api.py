from decimal import Decimal

from fastapi.testclient import TestClient

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus
from sanny_crypto.exchange.bitbank.models import Ticker
from sanny_crypto.main import app


class FakeCatalog:
    async def get_pairs(self):
        return [BitbankPairInfo(
            name="atom_jpy", base_asset="atom", quote_asset="jpy", unit_amount="0.01",
            is_enabled=True, stop_order=False, stop_order_and_cancel=False,
            stop_buy_order=False, stop_sell_order=False,
        )]

    async def get_statuses(self):
        return [BitbankPairStatus(pair="atom_jpy", status="NORMAL", min_amount="0.01")]


def test_market_scanner_api_uses_dynamic_pair_catalog(monkeypatch):
    with TestClient(app) as client:
        async def get_tickers(quote_currency=None):
            return [Ticker(
                pair="atom_jpy", buy=Decimal("99.95"), sell=Decimal("100.05"),
                high=Decimal("110"), low=Decimal("90"), open=Decimal("95"),
                last=Decimal("100"), vol=Decimal("100000"), timestamp=1_800_000_000_000,
            )]
        monkeypatch.setattr(client.app.state.bitbank_public_client, "get_tickers", get_tickers)
        client.app.state.bitbank_catalog_client = FakeCatalog()
        response = client.get("/api/v1/scanner/bitbank/jpy")
    assert response.status_code == 200
    assert response.json()["universe_count"] == 1
    assert response.json()["candidates"][0]["pair"] == "atom_jpy"
