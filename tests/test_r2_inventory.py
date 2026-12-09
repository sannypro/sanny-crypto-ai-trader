import hashlib

import pytest

from sanny_crypto.market_data.models import NormalizedMarketEvent
from sanny_crypto.market_data.storage import SQLAlchemyMarketEventRepository


def _event(pair, interval, timestamp, received, source="rest_historical"):
    event_id = hashlib.sha256(
        f"{pair}|{interval}|{timestamp}|{received}|{source}".encode()
    ).hexdigest()
    return NormalizedMarketEvent(
        event_id=event_id,
        exchange="bitbank",
        pair=pair,
        event_type="candle",
        source=source,
        event_timestamp_ms=timestamp,
        received_at_ms=received,
        payload={
            "pair": pair,
            "interval": interval,
            "timestamp": timestamp,
            "open": "1",
            "high": "2",
            "low": "0.5",
            "close": "1.5",
            "volume": "10",
            "is_closed": True,
        },
    )


@pytest.mark.asyncio
async def test_archive_inventory_groups_raw_historical_revisions_by_utc_partition():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        day_start = 1_800_000_000_000
        events = [
            _event("btc_jpy", "1min", day_start, day_start + 10),
            _event("btc_jpy", "1min", day_start, day_start + 20),
            _event("btc_jpy", "5min", day_start, day_start + 30),
            _event("eth_jpy", "1min", day_start, day_start + 40),
            _event("btc_jpy", "1min", day_start + 60_000, day_start + 60_010,
                   source="aggregated_trade"),
        ]
        assert await repository.append_events(events) == len(events)

        inventory = await repository.list_historical_candle_archive_inventory(
            start_timestamp_ms=day_start - 1,
            end_timestamp_ms=day_start + 86_400_000,
            limit=100,
        )
        assert inventory == [
            {
                "pair": "btc_jpy",
                "interval": "1min",
                "event_date_utc": "2027-01-15",
                "source_row_count": 2,
                "payload_text_bytes_estimate": inventory[0]["payload_text_bytes_estimate"],
            },
            {
                "pair": "btc_jpy",
                "interval": "5min",
                "event_date_utc": "2027-01-15",
                "source_row_count": 1,
                "payload_text_bytes_estimate": inventory[1]["payload_text_bytes_estimate"],
            },
            {
                "pair": "eth_jpy",
                "interval": "1min",
                "event_date_utc": "2027-01-15",
                "source_row_count": 1,
                "payload_text_bytes_estimate": inventory[2]["payload_text_bytes_estimate"],
            },
        ]
        assert all(row["payload_text_bytes_estimate"] > 0 for row in inventory)

        filtered = await repository.list_historical_candle_archive_inventory(
            start_timestamp_ms=day_start - 1,
            end_timestamp_ms=day_start + 86_400_000,
            pair="BTC_JPY",
            limit=100,
        )
        assert {row["pair"] for row in filtered} == {"btc_jpy"}
        assert sum(row["source_row_count"] for row in filtered) == 3
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_archive_inventory_rejects_ranges_over_31_days_and_invalid_limits():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        with pytest.raises(ValueError, match="31 days"):
            await repository.list_historical_candle_archive_inventory(
                start_timestamp_ms=0,
                end_timestamp_ms=32 * 86_400_000,
            )
        with pytest.raises(ValueError, match="limit"):
            await repository.list_historical_candle_archive_inventory(
                start_timestamp_ms=0,
                end_timestamp_ms=86_400_000,
                limit=1001,
            )
    finally:
        await repository.close()
