import os
from decimal import Decimal

from sqlalchemy import event
from sqlalchemy.dialects import postgresql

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

        timing = repository.drain_write_timing_window()
        assert timing["repository_serialize_count"] == 2
        assert timing["repository_statement_prepare_count"] == 2
        assert timing["repository_connection_acquire_count"] == 2
        assert timing["repository_transaction_begin_count"] == 2
        assert timing["repository_sql_execute_count"] == 2
        assert timing["repository_result_materialize_count"] == 2
        assert timing["repository_transaction_complete_count"] == 2
        assert timing["repository_connection_release_count"] == 2
        assert repository.drain_write_timing_window() == {}

        rows = await repository.list_events(limit=10, pair="BTC_JPY", event_type="ticker")
        assert len(rows) == 1
        assert rows[0].event_id == event.event_id
        assert rows[0].payload["last"] == "100"
    finally:
        await repository.close()




@pytest.mark.asyncio
async def test_sqlite_repository_tracks_read_path_rows_and_drains_metrics():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        ticker = _event()
        candle = _candle_event(
            "btc_jpy", "1min", 1_800_000_000_000, 1_800_000_000_010
        )
        assert await repository.append_event(ticker) is True
        assert await repository.append_event(candle) is True

        assert len(await repository.list_events(limit=10)) == 2
        assert len(await repository.list_candle_events(
            pair="btc_jpy", interval="1min", limit=10
        )) == 1
        assert await repository.count_candle_events_for_range(
            pair="btc_jpy", interval="1min",
            start_timestamp_ms=1_799_999_000_000,
            end_timestamp_ms=1_800_001_000_000,
        ) == 1
        daily = await repository.count_candle_events_by_utc_day(
            pairs=["btc_jpy"],
            start_timestamp_ms=1_799_999_000_000,
            end_timestamp_ms=1_800_001_000_000,
        )
        assert len(daily) == 1
        persisted = await repository.get_persisted_candle_timestamps(
            pair="btc_jpy",
            interval="1min",
            timestamps_ms=[1_800_000_000_000],
        )
        assert persisted == {1_800_000_000_000}

        metrics = repository.drain_read_timing_window()
        assert metrics["repository_read_list_events_count"] == 1
        assert metrics["repository_read_list_events_rows_total"] == 2
        assert metrics["repository_read_list_candle_events_count"] == 1
        assert metrics["repository_read_list_candle_events_rows_total"] == 1
        assert metrics["repository_read_count_candle_events_for_range_count"] == 1
        assert metrics["repository_read_count_candle_events_for_range_rows_total"] == 1
        assert metrics["repository_read_count_candle_events_by_utc_day_count"] == 1
        assert metrics["repository_read_count_candle_events_by_utc_day_rows_total"] == 1
        assert metrics["repository_read_get_persisted_candle_timestamps_count"] == 1
        assert metrics["repository_read_get_persisted_candle_timestamps_rows_total"] == 1
        for method in (
            "list_events",
            "list_candle_events",
            "count_candle_events_for_range",
            "count_candle_events_by_utc_day",
            "get_persisted_candle_timestamps",
        ):
            assert metrics[f"repository_read_{method}_connection_acquire_count"] == 1
            assert metrics[f"repository_read_{method}_connection_release_count"] == 1
            assert metrics[f"repository_read_{method}_statement_execute_count"] == 1
            assert metrics[f"repository_read_{method}_result_materialize_count"] == 1
        assert all(
            value == 0 for key, value in metrics.items()
            if key.endswith("_errors") or key.endswith("_timeouts")
        )
        assert repository.drain_read_timing_window() == {}
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_sqlite_repository_batches_exact_backfill_timestamp_membership():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        timestamps = {
            ("btc_jpy", "1min", 1_800_000_000_000): _candle_event(
                "btc_jpy", "1min", 1_800_000_000_000, 1_800_000_000_100,
                source="rest_historical", is_closed=False,
            ),
            ("btc_jpy", "1min", 1_800_000_060_000): _candle_event(
                "btc_jpy", "1min", 1_800_000_060_000, 1_800_000_000_101,
                source="aggregated_trade", is_closed=True,
            ),
            ("btc_jpy", "1min", 1_800_000_120_000): _candle_event(
                "btc_jpy", "1min", 1_800_000_120_000, 1_800_000_000_102,
                source="aggregated_trade", is_closed=False,
            ),
            ("btc_jpy", "5min", 1_800_000_000_000): _candle_event(
                "btc_jpy", "5min", 1_800_000_000_000, 1_800_000_000_103,
            ),
            ("eth_jpy", "1min", 1_800_000_000_000): _candle_event(
                "eth_jpy", "1min", 1_800_000_000_000, 1_800_000_000_104,
            ),
        }
        for item in timestamps.values():
            assert await repository.append_event(item) is True

        result = await repository.get_persisted_candle_timestamp_sets(
            checkpoints=[
                {
                    "pair": "btc_jpy", "interval": "1min",
                    "expected_timestamps_ms": [
                        1_800_000_000_000, 1_800_000_060_000,
                    ],
                },
                {
                    "pair": "btc_jpy", "interval": "5min",
                    "expected_timestamps_ms": [1_800_000_000_000],
                },
                {
                    "pair": "eth_jpy", "interval": "1min",
                    "expected_timestamps_ms": [1_800_000_000_000],
                },
            ],
        )

        assert result[("btc_jpy", "1min")] == {
            1_800_000_000_000, 1_800_000_060_000,
        }
        assert result[("btc_jpy", "5min")] == {1_800_000_000_000}
        assert result[("eth_jpy", "1min")] == {1_800_000_000_000}
        metrics = repository.drain_read_timing_window()
        assert metrics["repository_read_get_persisted_candle_timestamp_sets_count"] == 1
        assert not any(
            value for key, value in metrics.items()
            if key.endswith("_errors") or key.endswith("_timeouts")
        )
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_sqlite_repository_counts_read_errors_and_timeouts_without_query_text():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    current_error: Exception = RuntimeError("synthetic read failure")

    def fail_market_event_select(connection, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT") and "MARKET_EVENTS" in statement.upper():
            raise current_error

    event.listen(repository.engine.sync_engine, "before_cursor_execute", fail_market_event_select)
    try:
        with pytest.raises(RuntimeError, match="synthetic read failure"):
            await repository.list_events(limit=10)
        current_error = TimeoutError("synthetic read timeout")
        with pytest.raises(TimeoutError, match="synthetic read timeout"):
            await repository.list_events(limit=10)
    finally:
        event.remove(repository.engine.sync_engine, "before_cursor_execute", fail_market_event_select)

    try:
        metrics = repository.drain_read_timing_window()
        assert metrics["repository_read_list_events_count"] == 2
        assert metrics["repository_read_list_events_errors"] == 2
        assert metrics["repository_read_list_events_timeouts"] == 1
        assert metrics["repository_read_list_events_rows_total"] == 0
        assert repository.drain_read_timing_window() == {}
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_sqlite_repository_tracks_and_drains_pool_lifecycle_metrics():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        assert await repository.append_event(_event()) is True
        metrics = repository.drain_pool_lifecycle_window()

        assert metrics["pool_connect_count"] >= 1
        assert metrics["pool_checkout_count"] >= 2
        assert metrics["pool_checkin_count"] >= 2
        assert metrics["pool_connection_age_count"] >= 2
        assert metrics["pool_connection_age_total_ms"] >= 0
        assert metrics["pool_connection_age_max_ms"] >= 0
        assert repository.drain_pool_lifecycle_window() == {}

        target = repository._pool_event_target
        listeners = dict(repository._pool_event_listeners)
    finally:
        await repository.close()

    assert target is not None
    for event_name, listener in listeners.items():
        assert not event.contains(target, event_name, listener)


@pytest.mark.asyncio
async def test_sqlite_repository_rolls_back_and_releases_connection_after_write_error():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    fail_once = True

    def fail_first_insert(connection, cursor, statement, parameters, context, executemany):
        nonlocal fail_once
        if fail_once and statement.lstrip().upper().startswith("INSERT INTO MARKET_EVENTS"):
            fail_once = False
            raise RuntimeError("synthetic repository write failure")

    event.listen(repository.engine.sync_engine, "before_cursor_execute", fail_first_insert)
    try:
        item = _event()
        with pytest.raises(RuntimeError, match="synthetic repository write failure"):
            await repository.append_event(item)
    finally:
        event.remove(repository.engine.sync_engine, "before_cursor_execute", fail_first_insert)

    try:
        assert await repository.append_event(item) is True
        timing = repository.drain_write_timing_window()
        assert timing["repository_connection_acquire_count"] == 2
        assert timing["repository_transaction_begin_count"] == 2
        assert timing["repository_transaction_complete_count"] == 2
        assert timing["repository_connection_release_count"] == 2
        rows = await repository.list_events(limit=10)
        assert len(rows) == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_sqlite_repository_bulk_appends_events_and_deduplicates():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        first = _event()
        second = _event(timestamp=1_700_000_000_100)
        statements = []

        def record_statement(connection, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("INSERT INTO MARKET_EVENTS"):
                statements.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", record_statement)
        assert await repository.append_events([first, second, first]) == 2
        assert await repository.append_events([first, second]) == 0
        event.remove(repository.engine.sync_engine, "before_cursor_execute", record_statement)

        timing = repository.drain_write_timing_window()
        assert timing["repository_deduplication_count"] == 2
        assert timing["repository_connection_acquire_count"] == 2
        assert timing["repository_transaction_begin_count"] == 2
        assert timing["repository_connection_release_count"] == 2
        assert timing["repository_serialize_count"] == 2
        assert timing["repository_statement_prepare_count"] == 2
        assert timing["repository_sql_execute_count"] == 2
        assert timing["repository_result_materialize_count"] == 2
        assert timing["repository_transaction_complete_count"] == 2
        assert repository.drain_write_timing_window() == {}

        assert len(statements) == 2
        assert all("), (" in statement for statement in statements)
        rows = await repository.list_events(limit=10)
        assert {row.event_id for row in rows} == {first.event_id, second.event_id}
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



def _candle_event(pair, interval, timestamp, received_at, *, source="rest_historical", is_closed=True):
    from hashlib import sha256

    from sanny_crypto.market_data.models import NormalizedMarketEvent

    event_key = f"{pair}|{interval}|{timestamp}|{received_at}"
    event_id = sha256(event_key.encode("utf-8")).hexdigest()
    return NormalizedMarketEvent(
        event_id=event_id,
        exchange="bitbank",
        pair=pair,
        event_type="candle",
        source=source,
        event_timestamp_ms=timestamp,
        received_at_ms=received_at,
        payload={
            "pair": pair, "interval": interval,
            "open": "100", "high": "101", "low": "99", "close": "100.5",
            "volume": "1000", "timestamp": timestamp, "is_closed": is_closed,
        },
    )


@pytest.mark.asyncio
async def test_sqlite_repository_filters_candle_history_by_pair_and_timeframe():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        one_min = _candle_event("btc_jpy", "1min", 1_800_000_000_000, 1_800_000_000_100)
        five_min = _candle_event("btc_jpy", "5min", 1_800_000_000_000, 1_800_000_000_101)
        eth_min = _candle_event("eth_jpy", "1min", 1_800_000_000_000, 1_800_000_000_102)
        open_revision = _candle_event(
            "btc_jpy", "1min", 1_800_000_060_000, 1_800_000_000_103,
            source="aggregated_trade", is_closed=False,
        )
        closed_revision = _candle_event(
            "btc_jpy", "1min", 1_800_000_060_000, 1_800_000_000_104,
            source="aggregated_trade", is_closed=True,
        )
        for item in (one_min, five_min, eth_min, open_revision, closed_revision):
            assert await repository.append_event(item) is True

        rows = await repository.list_candle_events(
            pair="BTC_JPY", interval="1min", limit=100,
        )
        assert len(rows) == 2
        assert all(rows[i].pair == "btc_jpy" for i in range(len(rows)))
        assert all(rows[i].payload["interval"] == "1min" for i in range(len(rows)))
        assert all(rows[i].payload["is_closed"] is True for i in range(len(rows)))
        assert {row.received_at_ms for row in rows} == {1_800_000_000_100, 1_800_000_000_104}
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_candle_history_repository_accepts_large_bounded_query():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        rows = await repository.list_candle_events(
            pair="btc_jpy", interval="1min", limit=36000,
        )
        assert rows == []
        with pytest.raises(ValueError):
            await repository.list_candle_events(
                pair="btc_jpy", interval="1min", limit=36001,
            )
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_sqlite_candle_history_returns_latest_revision_per_timeframe():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        timestamp = 1_800_000_000_000
        older = _candle_event("btc_jpy", "1min", timestamp, timestamp + 10)
        latest = _candle_event("btc_jpy", "1min", timestamp, timestamp + 20)
        other_interval = _candle_event("btc_jpy", "5min", timestamp, timestamp + 30)
        for item in (older, latest, other_interval):
            assert await repository.append_event(item) is True

        rows = await repository.list_candle_events(
            pair="btc_jpy", interval="1min", limit=100,
        )
        assert len(rows) == 1
        assert rows[0].received_at_ms == timestamp + 20
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_candle_history_deduplicates_revisions_before_applying_limit():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        timestamp = 1_800_000_000_000
        events = (
            _candle_event("btc_jpy", "1min", timestamp, timestamp + 10),
            _candle_event(
                "btc_jpy", "1min", timestamp, timestamp + 20,
                source="aggregated_trade",
            ),
            _candle_event(
                "btc_jpy", "1min", timestamp + 60_000, timestamp + 60_010,
            ),
            _candle_event(
                "btc_jpy", "1min", timestamp + 60_000, timestamp + 60_020,
                source="aggregated_trade",
            ),
            _candle_event(
                "btc_jpy", "1min", timestamp + 120_000, timestamp + 120_010,
            ),
        )
        for event in events:
            assert await repository.append_event(event) is True

        rows = await repository.list_candle_events(
            pair="btc_jpy", interval="1min", limit=2,
        )

        assert [row.event_timestamp_ms for row in rows] == [
            timestamp + 120_000,
            timestamp + 60_000,
        ]
        assert [row.received_at_ms for row in rows] == [
            timestamp + 120_010,
            timestamp + 60_020,
        ]
        assert len({row.event_timestamp_ms for row in rows}) == 2
    finally:
        await repository.close()




@pytest.mark.asyncio
async def test_sqlite_repository_counts_persisted_candles_by_pair_interval_and_utc_day():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        start = 1_800_000_000_000
        rows = (
            _candle_event("btc_jpy", "5min", start, start + 10),
            _candle_event("btc_jpy", "5min", start + 300_000, start + 20),
            _candle_event("btc_jpy", "1min", start, start + 30),
            _candle_event("eth_jpy", "5min", start, start + 40),
            _candle_event("btc_jpy", "5min", start + 86_400_000, start + 50),
        )
        for event in rows:
            assert await repository.append_event(event)

        assert await repository.count_candle_events_for_range(
            pair="BTC_JPY",
            interval="5min",
            start_timestamp_ms=start,
            end_timestamp_ms=start + 86_400_000,
        ) == 2
        assert await repository.count_candle_events_for_range(
            pair="btc_jpy",
            interval="1min",
            start_timestamp_ms=start,
            end_timestamp_ms=start + 86_400_000,
        ) == 1
        batched = await repository.count_candle_events_by_utc_day(
            pairs=["btc_jpy", "eth_jpy"],
            start_timestamp_ms=start,
            end_timestamp_ms=start + 2 * 86_400_000,
        )
        assert batched[("btc_jpy", "5min", start // 86_400_000)] == 2
        assert batched[("btc_jpy", "1min", start // 86_400_000)] == 1
        assert batched[("btc_jpy", "5min", start // 86_400_000 + 1)] == 1
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_repository_verifies_exact_persisted_closed_candle_timestamps():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        start = 1_800_000_000_000
        events = (
            _candle_event("btc_jpy", "1min", start, start + 10),
            _candle_event("btc_jpy", "1min", start + 60_000, start + 20),
            _candle_event("btc_jpy", "5min", start + 120_000, start + 30),
            _candle_event(
                "btc_jpy", "1min", start + 180_000, start + 40,
                source="aggregated_trade", is_closed=False,
            ),
            _candle_event("eth_jpy", "1min", start + 240_000, start + 50),
        )
        for event in events:
            assert await repository.append_event(event)

        persisted = await repository.get_persisted_candle_timestamps(
            pair="BTC_JPY",
            interval="1min",
            timestamps_ms=[
                start,
                start + 60_000,
                start + 120_000,
                start + 180_000,
                start + 240_000,
            ],
        )
        assert persisted == {start, start + 60_000}
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_postgres_candle_history_uses_single_ordered_distinct_on_query():
    class CaptureResult:
        def mappings(self):
            return self

        def all(self):
            return []

    class CaptureConnection:
        statement = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def execute(self, statement):
            self.statement = statement
            return CaptureResult()

    class CaptureEngine:
        dialect = postgresql.dialect()

        def __init__(self):
            self.connection = CaptureConnection()

        def connect(self):
            return self.connection

    engine = CaptureEngine()
    repository = SQLAlchemyMarketEventRepository(
        "postgresql+asyncpg://unused:unused@localhost/unused",
        engine=engine,
    )

    rows = await repository.list_candle_events(
        pair="btc_jpy",
        interval="1min",
        limit=12000,
        start_timestamp_ms=1_799_999_000_000,
        end_timestamp_ms=1_799_999_500_000,
    )

    assert rows == []
    compiled = str(engine.connection.statement.compile(
        dialect=postgresql.dialect(),
        compile_kwargs={"literal_binds": True},
    ))
    assert "SELECT DISTINCT ON (market_events.event_timestamp_ms)" in compiled
    assert "ORDER BY market_events.event_timestamp_ms DESC" in compiled
    assert "market_events.received_at_ms DESC" in compiled
    assert "market_events.event_id DESC" in compiled
    assert "LIMIT 12000" in compiled
    assert "event_timestamp_ms >= 1799999000000" in compiled
    assert "event_timestamp_ms < 1799999500000" in compiled
    # Complete candle rows are selected directly; there is no per-row primary-key rejoin.
    assert "market_events.payload" in compiled
    assert "JOIN (" not in compiled
    assert "latest_candle_revisions" not in compiled




@pytest.mark.asyncio
async def test_candle_history_accepts_bounded_statement_timeout():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        rows = await repository.list_candle_events(
            pair="btc_jpy",
            interval="1min",
            limit=60,
            statement_timeout_ms=15_000,
        )
        assert rows == []
        with pytest.raises(ValueError, match="statement timeout"):
            await repository.list_candle_events(
                pair="btc_jpy",
                interval="1min",
                statement_timeout_ms=0,
            )
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_postgres_batched_candle_coverage_query_has_local_statement_timeout():
    class CaptureResult:
        def all(self):
            return []

    class CaptureConnection:
        def __init__(self):
            self.statements = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def execute(self, statement, parameters=None):
            self.statements.append((statement, parameters))
            return CaptureResult()

    class CaptureEngine:
        dialect = postgresql.dialect()

        def __init__(self):
            self.connection = CaptureConnection()

        def begin(self):
            return self.connection

    engine = CaptureEngine()
    repository = SQLAlchemyMarketEventRepository(
        "postgresql+asyncpg://unused:unused@localhost/unused",
        engine=engine,
    )

    rows = await repository.count_candle_events_by_utc_day(
        pairs=["btc_jpy", "eth_jpy"],
        start_timestamp_ms=1_800_000_000_000,
        end_timestamp_ms=1_800_000_864_000,
        statement_timeout_ms=12_000,
    )

    assert rows == {}
    assert len(engine.connection.statements) == 2
    timeout_statement, timeout_params = engine.connection.statements[0]
    assert "set_config('statement_timeout'" in str(timeout_statement)
    assert timeout_params == {"timeout": "12000ms"}
    coverage_statement, _ = engine.connection.statements[1]
    compiled = str(coverage_statement.compile(
        dialect=postgresql.dialect(),
        compile_kwargs={"literal_binds": True},
    ))
    assert "GROUP BY" in compiled
    assert "market_events.event_timestamp_ms >= 1800000000000" in compiled
    assert "market_events.event_timestamp_ms < 1800000864000" in compiled


@pytest.mark.asyncio
async def test_batched_candle_coverage_rejects_invalid_statement_timeout():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    with pytest.raises(ValueError, match="statement timeout"):
        await repository.count_candle_events_by_utc_day(
            pairs=["btc_jpy"],
            start_timestamp_ms=1_800_000_000_000,
            end_timestamp_ms=1_800_000_864_000,
            statement_timeout_ms=0,
        )


@pytest.mark.asyncio
async def test_sqlite_candle_history_pages_do_not_overlap_and_keep_latest_revisions():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        start = 1_800_000_000_000
        events = []
        for offset in range(5):
            timestamp = start + offset * 60_000
            events.append(_candle_event("btc_jpy", "1min", timestamp, timestamp + 10))
            if offset in {1, 3}:
                events.append(
                    _candle_event(
                        "btc_jpy", "1min", timestamp, timestamp + 20,
                        source="aggregated_trade",
                    )
                )
        for event in events:
            assert await repository.append_event(event)

        first = await repository.list_candle_events_page(
            pair="btc_jpy", interval="1min", limit=2,
            start_timestamp_ms=start,
        )
        assert [row.event_timestamp_ms for row in first] == [
            start + 4 * 60_000, start + 3 * 60_000,
        ]
        assert first[1].received_at_ms == start + 3 * 60_000 + 20

        second = await repository.list_candle_events_page(
            pair="btc_jpy", interval="1min", limit=2,
            start_timestamp_ms=start,
            end_timestamp_ms=first[-1].event_timestamp_ms,
        )
        assert [row.event_timestamp_ms for row in second] == [
            start + 2 * 60_000, start + 1 * 60_000,
        ]
        assert second[-1].received_at_ms == start + 60_000 + 20

        third = await repository.list_candle_events_page(
            pair="btc_jpy", interval="1min", limit=2,
            start_timestamp_ms=start,
            end_timestamp_ms=second[-1].event_timestamp_ms,
        )
        assert [row.event_timestamp_ms for row in third] == [start]
        assert not (
            {row.event_timestamp_ms for row in first}
            & {row.event_timestamp_ms for row in second}
        )
        assert not (
            {row.event_timestamp_ms for row in second}
            & {row.event_timestamp_ms for row in third}
        )
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_candle_history_page_rejects_end_before_start():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    with pytest.raises(ValueError, match="end timestamp"):
        await repository.list_candle_events_page(
            pair="btc_jpy",
            interval="1min",
            limit=100,
            start_timestamp_ms=2_000,
            end_timestamp_ms=2_000,
        )


@pytest.mark.asyncio
async def test_sqlite_repository_uses_full_readiness_fallback_instead_of_postgres_summary():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        summary = await repository.get_candle_readiness_summary(
            pair="btc_jpy",
            now_ms=1_800_000_000_000,
            required_counts={"1min": 9600, "5min": 1920, "15min": 640},
        )
        assert summary is None
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_postgres_readiness_summary_uses_narrow_single_pass_aggregation():
    class CaptureResult:
        def __init__(self, rows=None):
            self.rows = rows or []

        def mappings(self):
            return self

        def all(self):
            return self.rows

    class CaptureConnection:
        def __init__(self):
            self.statements = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def execute(self, statement, parameters=None):
            self.statements.append((str(statement), parameters))
            if "WITH params AS" in str(statement):
                return CaptureResult([
                    {
                        "interval_name": "1min",
                        "candle_count": 9600,
                        "first_ts": 1_799_400_000_000,
                        "last_ts": 1_799_975_940_000,
                        "invalid_or_unclosed_count": 0,
                        "invalid_ohlc_count": 0,
                        "gap_count": 0,
                        "non_monotonic_count": 0,
                    },
                    {
                        "interval_name": "5min",
                        "candle_count": 1920,
                        "first_ts": 1_799_400_000_000,
                        "last_ts": 1_799_975_700_000,
                        "invalid_or_unclosed_count": 0,
                        "invalid_ohlc_count": 0,
                        "gap_count": 0,
                        "non_monotonic_count": 0,
                    },
                    {
                        "interval_name": "15min",
                        "candle_count": 640,
                        "first_ts": 1_799_400_000_000,
                        "last_ts": 1_799_975_100_000,
                        "invalid_or_unclosed_count": 0,
                        "invalid_ohlc_count": 0,
                        "gap_count": 0,
                        "non_monotonic_count": 0,
                    },
                ])
            return CaptureResult()

    class CaptureEngine:
        dialect = postgresql.dialect()

        def __init__(self):
            self.connection = CaptureConnection()

        def connect(self):
            return self.connection

    engine = CaptureEngine()
    repository = SQLAlchemyMarketEventRepository(
        "postgresql+asyncpg://unused:unused@localhost/unused",
        engine=engine,
    )

    summary = await repository.get_candle_readiness_summary(
        pair="BTC_JPY",
        now_ms=1_800_000_000_000,
        required_counts={"1min": 9600, "5min": 1920, "15min": 640},
    )

    assert summary["1min"]["candle_count"] == 9600
    assert summary["5min"]["candle_count"] == 1920
    assert summary["15min"]["candle_count"] == 640
    assert len(engine.connection.statements) == 2
    timeout_sql, timeout_params = engine.connection.statements[0]
    assert "set_config('statement_timeout'" in timeout_sql
    assert timeout_params == {"timeout": "15000ms"}
    readiness_sql, params = engine.connection.statements[1]
    assert params["pair"] == "btc_jpy"
    assert "DISTINCT ON (interval_name, candle_ts)" in readiness_sql
    assert "payload->>'open'" in readiness_sql
    assert "event_timestamp_ms AS candle_ts" in readiness_sql
    assert "payload->>'timestamp' AS payload_timestamp" in readiness_sql
    assert "payload_timestamp = event_timestamp_ms::text" in readiness_sql
    assert "payload->>'timestamp' ~" not in readiness_sql
    assert "event_timestamp_ms > p.now_ms - c.interval_ms" in readiness_sql
    assert "event_timestamp_ms > now_ms - interval_ms" in readiness_sql
    closed_filter_position = readiness_sql.index("WHEN payload->>'is_closed' = 'false'")
    limit_position = readiness_sql.index("LIMIT c.required_count")
    assert closed_filter_position < limit_position
    assert "SELECT *" not in readiness_sql
    assert "gap_stats AS" not in readiness_sql
    assert readiness_sql.count("FROM payload_deduped") == 1
    assert "FROM ordered" in readiness_sql

@pytest.mark.asyncio
async def test_sqlite_repository_bulk_appends_events_and_returns_inserted_ids():
    repository = SQLAlchemyMarketEventRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize()
    try:
        first = _event()
        second = _event(timestamp=1_700_000_000_100)
        assert await repository.append_events_with_ids([first, second]) == {
            first.event_id, second.event_id
        }
        assert await repository.append_events_with_ids([first, second]) == set()
        rows = await repository.list_events(limit=10)
        assert {row.event_id for row in rows} == {first.event_id, second.event_id}
    finally:
        await repository.close()



@pytest.mark.asyncio
@pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"),
    reason="requires the disposable PostgreSQL integration database",
)
async def test_postgres_readiness_summary_excludes_unclosed_historical_rows_before_limit():
    """An open REST candle must not consume a slot needed by an older closed candle."""
    repository = SQLAlchemyMarketEventRepository(os.environ["TEST_POSTGRES_URL"])
    await repository.initialize()
    try:
        pair = "readiness_limit_regression_jpy"
        now_ms = 1_800_000_000_000
        interval_ms = {"1min": 60_000, "5min": 300_000, "15min": 900_000}
        required_counts = {"1min": 2, "5min": 2, "15min": 2}
        events = []
        for interval, duration_ms in interval_ms.items():
            for offset in (2, 1):
                timestamp = now_ms - offset * duration_ms
                events.append(_candle_event(
                    pair, interval, timestamp, timestamp + 10, is_closed=True,
                ))
            # This latest historical response is not closed yet. Before the fix it
            # entered the LATERAL LIMIT, then was discarded in classified, leaving
            # only one valid candle instead of the two older closed candles.
            events.append(_candle_event(
                pair, interval, now_ms, now_ms + 10, is_closed=False,
            ))
            # Even a contradictory true flag must not make a future candle eligible.
            events.append(_candle_event(
                pair, interval, now_ms + duration_ms, now_ms + 20, is_closed=True,
            ))

        assert await repository.append_events(events) == len(events)
        summary = await repository.get_candle_readiness_summary(
            pair=pair,
            now_ms=now_ms,
            required_counts=required_counts,
        )
        assert summary is not None
        for interval in required_counts:
            assert summary[interval]["candle_count"] == 2
            assert summary[interval]["last_ts"] == now_ms - interval_ms[interval]
            assert summary[interval]["invalid_or_unclosed_count"] == 0
            assert summary[interval]["invalid_ohlc_count"] == 0
            assert summary[interval]["gap_count"] == 0
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_postgres_checkpoint_timestamp_membership_query_has_local_statement_timeout():
    class CaptureResult:
        def __init__(self, rows=None):
            self.rows = rows or []

        def mappings(self):
            return self

        def all(self):
            return self.rows

    class CaptureConnection:
        def __init__(self):
            self.statements = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def execute(self, statement, parameters=None):
            self.statements.append((str(statement), parameters))
            if "FROM market_events" in str(statement):
                return CaptureResult([{
                    "pair": "btc_jpy",
                    "event_timestamp_ms": 1_000,
                    "source": "rest_historical",
                    "payload": {"interval": "1min"},
                }])
            return CaptureResult()

    class CaptureEngine:
        dialect = postgresql.dialect()

        def __init__(self):
            self.connection = CaptureConnection()

        def connect(self):
            return self.connection

    engine = CaptureEngine()
    repository = SQLAlchemyMarketEventRepository(
        "postgresql+asyncpg://unused:unused@localhost/unused",
        engine=engine,
    )
    result = await repository.get_persisted_candle_timestamp_sets(
        checkpoints=[{
            "pair": "btc_jpy",
            "interval": "1min",
            "expected_timestamps_ms": [1_000, 2_000],
        }],
    )

    assert result == {("btc_jpy", "1min"): {1_000}}
    assert len(engine.connection.statements) == 2
    timeout_sql, timeout_params = engine.connection.statements[0]
    assert "set_config('statement_timeout'" in timeout_sql
    assert timeout_params == {"timeout": "15000ms"}
    membership_sql, _ = engine.connection.statements[1]
    assert "market_events.event_timestamp_ms IN" in membership_sql
