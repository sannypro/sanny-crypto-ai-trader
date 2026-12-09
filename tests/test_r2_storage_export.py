import hashlib

import pytest

from sanny_crypto.market_data.models import NormalizedMarketEvent
from sanny_crypto.market_data.storage import SQLAlchemyMarketEventRepository


def _historical_event(
    pair: str,
    interval: str,
    timestamp_ms: int,
    received_at_ms: int,
    *,
    source: str = "rest_historical",
) -> NormalizedMarketEvent:
    event_id = hashlib.sha256(
        f"{pair}|{interval}|{timestamp_ms}|{received_at_ms}|{source}".encode()
    ).hexdigest()
    return NormalizedMarketEvent(
        event_id=event_id,
        exchange="bitbank",
        pair=pair,
        event_type="candle",
        source=source,
        event_timestamp_ms=timestamp_ms,
        received_at_ms=received_at_ms,
        payload={
            "pair": pair,
            "interval": interval,
            "open": "100",
            "high": "101",
            "low": "99",
            "close": "100.5",
            "volume": "1",
            "timestamp": timestamp_ms,
            "is_closed": True,
        },
    )


@pytest.mark.asyncio
async def test_archive_page_keyset_preserves_all_historical_revisions_and_filters_scope():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        day_start = 1_800_000_000_000
        events = [
            _historical_event("btc_jpy", "1min", day_start, day_start + 20),
            _historical_event("btc_jpy", "1min", day_start, day_start + 10),
            _historical_event("btc_jpy", "1min", day_start + 60_000, day_start + 70_000),
            _historical_event(
                "btc_jpy", "1min", day_start + 120_000, day_start + 130_000,
                source="aggregated_trade",
            ),
            _historical_event("btc_jpy", "5min", day_start, day_start + 30),
            _historical_event("eth_jpy", "1min", day_start, day_start + 40),
        ]
        assert await repository.append_events(events) == len(events)

        first_page = await repository.list_historical_candle_archive_page(
            pair="BTC_JPY",
            interval="1min",
            start_timestamp_ms=day_start,
            end_timestamp_ms=day_start + 86_400_000,
            limit=2,
        )
        assert len(first_page) == 2
        assert [item.received_at_ms for item in first_page] == [
            day_start + 10,
            day_start + 20,
        ]

        last = first_page[-1]
        second_page = await repository.list_historical_candle_archive_page(
            pair="btc_jpy",
            interval="1min",
            start_timestamp_ms=day_start,
            end_timestamp_ms=day_start + 86_400_000,
            limit=2,
            cursor=(last.event_timestamp_ms, last.received_at_ms, last.event_id),
        )
        assert len(second_page) == 1
        assert second_page[0].event_timestamp_ms == day_start + 60_000

        all_ids = {item.event_id for item in first_page + second_page}
        expected_ids = {
            item.event_id for item in events
            if item.source == "rest_historical"
            and item.pair == "btc_jpy"
            and item.payload["interval"] == "1min"
        }
        assert all_ids == expected_ids
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_archive_page_rejects_unbounded_or_invalid_partition_inputs():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        params = {
            "pair": "btc_jpy",
            "interval": "1min",
            "start_timestamp_ms": 1_800_000_000_000,
            "end_timestamp_ms": 1_800_086_400_000,
        }
        with pytest.raises(ValueError, match="limit"):
            await repository.list_historical_candle_archive_page(**params, limit=1001)
        with pytest.raises(ValueError, match="interval"):
            await repository.list_historical_candle_archive_page(
                **{**params, "interval": "1hour"}, limit=100
            )
        with pytest.raises(ValueError, match="range"):
            await repository.list_historical_candle_archive_page(
                **{**params, "end_timestamp_ms": params["start_timestamp_ms"]},
                limit=100,
            )
    finally:
        await repository.close()
