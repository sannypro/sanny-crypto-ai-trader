import time
from decimal import Decimal

from fastapi.testclient import TestClient

from sanny_crypto.exchange.bitbank.models import OrderBook, OrderBookLevel
from sanny_crypto.main import app


class FakeCatalog:
    async def get_pairs(self):
        from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo
        return [BitbankPairInfo(
            name="atom_jpy", base_asset="atom", quote_asset="jpy",
            unit_amount="0.01", is_enabled=True, stop_order=False,
            stop_order_and_cancel=False, stop_buy_order=False, stop_sell_order=False,
        )]

    async def get_statuses(self):
        from sanny_crypto.exchange.bitbank.catalog import BitbankPairStatus
        return [BitbankPairStatus(pair="atom_jpy", status="NORMAL", min_amount="0.01")]


def test_microstructure_api_fetches_depth_for_dynamic_shortlist(monkeypatch):
    with TestClient(app) as client:
        async def get_tickers(quote_currency=None):
            from sanny_crypto.exchange.bitbank.models import Ticker
            now_ms = int(time.time() * 1000)
            return [Ticker(
                pair="atom_jpy", buy=Decimal("99.95"), sell=Decimal("100.05"),
                high=Decimal("110"), low=Decimal("90"), open=Decimal("95"),
                last=Decimal("100"), vol=Decimal("100000"), timestamp=now_ms,
            )]

        async def get_depth(pair):
            now_ms = int(time.time() * 1000)
            return OrderBook(
                pair=pair, timestamp=now_ms, sequence_id="42",
                asks=[OrderBookLevel(price=Decimal("100.05"), amount=Decimal("1000"))],
                bids=[OrderBookLevel(price=Decimal("99.95"), amount=Decimal("1000"))],
            )

        monkeypatch.setattr(client.app.state.bitbank_public_client, "get_tickers", get_tickers)
        monkeypatch.setattr(client.app.state.bitbank_public_client, "get_depth", get_depth)
        client.app.state.bitbank_catalog_client = FakeCatalog()
        response = client.get("/api/v1/microstructure/bitbank/jpy?notional_jpy=1000")
    assert response.status_code == 200
    data = response.json()
    assert data["snapshots_requested"] == 1 and data["snapshots_received"] == 1
    assert data["candidates"][0]["pair"] == "atom_jpy"
    assert data["candidates"][0]["state"] == "ready"


def test_microstructure_api_validates_depth_notional():
    with TestClient(app) as client:
        response = client.get("/api/v1/microstructure/bitbank/jpy?notional_jpy=0")
    assert response.status_code == 422
