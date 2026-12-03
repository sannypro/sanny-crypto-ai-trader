from decimal import Decimal

import pytest

from sanny_crypto.exchange.bitbank.models import Ticker
from sanny_crypto.market_data.normalization import ticker_event
from sanny_crypto.market_data.storage import SQLAlchemyMarketEventRepository


def _event(timestamp=1_700_000_000_000):
    ticker = Ticker(
        pair="btc_jpy",
        sell=Decimal("101"),
        buy=Decimal("99"),
        high=Decimal("110"),
        low=Decimal("90"),
        open=Decimal("95"),
        last=Decimal("100"),
        vol=Decimal("10"),
        timestamp=timestamp,
    )
    return ticker_event(ticker, received_at_ms=timestamp + 10)


@pytest.mark.asyncio
async def test_sqlite_repository_persists_and_deduplicates_events():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        event = _event()
        assert await repository.append_event(event) is True
        assert await repository.append_event(event) is False

        rows = await repository.list_events(limit=10, pair="BTC_JPY", event_type="ticker")
        assert len(rows) == 1
        assert rows[0].event_id == event.event_id
        assert rows[0].payload["last"] == "100"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_sqlite_repository_filters_events_and_checks_limit():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        await repository.append_event(_event())
        assert await repository.list_events(limit=5, event_type="trade") == []
        with pytest.raises(ValueError):
            await repository.list_events(limit=0)
    finally:
        await repository.close()
