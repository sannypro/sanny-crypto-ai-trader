import pytest

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.database import create_database_engine
from sanny_crypto.paper.runner import database_target_diagnostics, has_walk_forward_history


@pytest.mark.asyncio
async def test_supabase_postgres_uri_is_normalized_for_asyncpg_and_ssl():
    engine = create_database_engine(
        "postgresql://runner:encoded%40password@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres?sslmode=require"
    )
    try:
        assert engine.sync_engine.url.drivername == "postgresql+asyncpg"
        assert "sslmode" not in engine.sync_engine.url.query
        assert engine.pool.size() == 4
        assert engine.pool._max_overflow == 0
        assert engine.pool._timeout == 30
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_sqlite_engine_remains_supported_for_local_tests(tmp_path):
    engine = create_database_engine(f"sqlite+aiosqlite:///{tmp_path / 'local.db'}")
    try:
        assert engine.sync_engine.url.drivername == "sqlite+aiosqlite"
    finally:
        await engine.dispose()


def _readiness_frames(*, five_count=1920, fifteen_count=640, gap_five=False):
    pair = "btc_jpy"
    base_ms = 1_800_000_000_000
    durations = {"1min": 60_000, "5min": 300_000, "15min": 900_000}
    counts = {"1min": 9600, "5min": five_count, "15min": fifteen_count}
    frames = {}
    for interval, count in counts.items():
        timestamps = [index * durations[interval] for index in range(count)]
        if interval == "5min" and gap_five and count >= 10:
            timestamps = [index * durations[interval] for index in range(count + 3) if index not in {500, 501, 502}]
        frames[interval] = [
            AnalysisCandle(
                pair=pair,
                interval=interval,
                open="100",
                high="101",
                low="99",
                close="100",
                volume="1",
                timestamp=base_ms + stamp,
                is_closed=True,
            )
            for stamp in timestamps
        ]
    now_ms = base_ms + 9600 * durations["1min"] + 120_000
    return pair, frames, now_ms


def test_walk_forward_history_uses_the_selector_exact_candle_minimums():
    pair, enough, now_ms = _readiness_frames()
    assert has_walk_forward_history(pair, enough, now_ms=now_ms)

    pair, too_few_five, now_ms = _readiness_frames(five_count=1919)
    assert not has_walk_forward_history(pair, too_few_five, now_ms=now_ms)

    pair, too_few_fifteen, now_ms = _readiness_frames(fifteen_count=639)
    assert not has_walk_forward_history(pair, too_few_fifteen, now_ms=now_ms)


def test_walk_forward_history_does_not_ignore_large_timeframe_gaps():
    pair, frames, now_ms = _readiness_frames(gap_five=True)
    assert not has_walk_forward_history(pair, frames, now_ms=now_ms)


def test_historical_backfill_skips_freshness_only_blockers():
    from types import SimpleNamespace

    from sanny_crypto.selection.coverage import requires_historical_backfill

    for reason in (
        "latest_1min_candle_is_stale",
        "latest_1min_close_timestamp_is_in_the_future",
        "latest_5min_close_timestamp_is_in_the_future",
        "latest_15min_close_timestamp_is_in_the_future",
    ):
        assert not requires_historical_backfill(
            SimpleNamespace(blocking_reasons=[reason])
        )

    assert not requires_historical_backfill(SimpleNamespace(blocking_reasons=[]))


def test_historical_backfill_keeps_independent_history_and_gap_blockers():
    from types import SimpleNamespace

    from sanny_crypto.selection.coverage import requires_historical_backfill

    assert requires_historical_backfill(SimpleNamespace(
        blocking_reasons=[
            "latest_1min_candle_is_stale",
            "insufficient_15min_candles:100_of_640",
        ]
    ))
    assert requires_historical_backfill(SimpleNamespace(
        blocking_reasons=["large_5min_candle_gaps:3"]
    ))
    assert requires_historical_backfill(SimpleNamespace(
        blocking_reasons=["invalid_ohlc_1min_candles"]
    ))


def test_database_diagnostics_identify_pooler_target_without_exposing_password():
    result = database_target_diagnostics(
        "postgresql://postgres.zseotgdiktzgidbuncjt:do-not-print@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres",
        "zseotgdiktzgidbuncjt",
    )
    assert result["username_matches_expected"] is True
    assert result["pooler_host_detected"] is True
    assert result["password_present"] is True
    assert "do-not-print" not in str(result)


def test_database_diagnostics_flag_wrong_project_username():
    result = database_target_diagnostics(
        "postgresql://postgres:secret@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres",
        "zseotgdiktzgidbuncjt",
    )
    assert result["username_matches_expected"] is False


def test_database_diagnostics_flag_wrong_direct_host():
    result = database_target_diagnostics(
        "postgresql://postgres:secret@db.otherproject.supabase.co:5432/postgres",
        "zseotgdiktzgidbuncjt",
    )
    assert result["host_matches_expected_project"] is False


def test_database_diagnostics_check_reserved_password_encoding_without_outputting_password():
    result = database_target_diagnostics(
        "postgresql://postgres.zseotgdiktzgidbuncjt:p%40ss%3Fword@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres",
        "zseotgdiktzgidbuncjt",
    )
    assert result["password_contains_reserved_chars"] is True
    assert result["password_reserved_chars_percent_encoded"] is True
    assert "p@ss?word" not in str(result)


def test_database_diagnostics_detect_unencoded_reserved_password_character():
    result = database_target_diagnostics(
        "postgresql://postgres.zseotgdiktzgidbuncjt:p$ssword@aws-1-ap-northeast-1.pooler.supabase.com:5432/postgres",
        "zseotgdiktzgidbuncjt",
    )
    assert result["password_contains_reserved_chars"] is True
    assert result["password_reserved_chars_percent_encoded"] is False


@pytest.mark.asyncio
async def test_postgres_metadata_initialization_revokes_client_grants_when_rls_exists():
    from sqlalchemy import Column, MetaData, Table
    from sqlalchemy.dialects.postgresql.base import PGDialect

    from sanny_crypto.database import initialize_metadata

    class FakeConnection:
        dialect = PGDialect()

        def __init__(self):
            self.calls = []

        async def run_sync(self, callback, *args):
            self.calls.append(("run_sync", None, None))

        scalar_values = [True, True]

        async def scalar(self, statement, params=None):
            self.calls.append(("scalar", str(statement), params))
            return self.scalar_values.pop(0)

        async def execute(self, statement, params=None):
            self.calls.append(("execute", str(statement), params))

    metadata = MetaData()
    Table("market_events", metadata, Column("event_id", __import__("sqlalchemy").String, primary_key=True))
    connection = FakeConnection()

    await initialize_metadata(connection, metadata)

    assert [kind for kind, _, _ in connection.calls] == [
        "run_sync", "scalar", "scalar", "execute"
    ]
    assert connection.calls[1][2] == {
        "schema_name": "public",
        "table_name": "market_events",
    }
    assert "aclexplode" in connection.calls[2][1]
    assert "REVOKE ALL PRIVILEGES" in connection.calls[3][1]
    assert "FROM anon, authenticated, PUBLIC" in connection.calls[3][1]


@pytest.mark.asyncio
async def test_postgres_metadata_initialization_enables_rls_when_missing():
    from sqlalchemy import Column, MetaData, String, Table
    from sqlalchemy.dialects.postgresql.base import PGDialect

    from sanny_crypto.database import initialize_metadata

    class FakeConnection:
        dialect = PGDialect()

        def __init__(self):
            self.calls = []

        async def run_sync(self, callback, *args):
            self.calls.append(("run_sync", None, None))

        scalar_values = [False, True]

        async def scalar(self, statement, params=None):
            self.calls.append(("scalar", str(statement), params))
            return self.scalar_values.pop(0)

        async def execute(self, statement, params=None):
            self.calls.append(("execute", str(statement), params))

    metadata = MetaData()
    Table("market_events", metadata, Column("event_id", String, primary_key=True))
    connection = FakeConnection()

    await initialize_metadata(connection, metadata)

    assert [kind for kind, _, _ in connection.calls] == [
        "run_sync", "scalar", "execute", "scalar", "execute"
    ]
    assert "ALTER TABLE" in connection.calls[2][1]
    assert "ENABLE ROW LEVEL SECURITY" in connection.calls[2][1]
    assert "REVOKE ALL PRIVILEGES" in connection.calls[4][1]


@pytest.mark.asyncio
async def test_postgres_metadata_initialization_skips_revoke_when_no_public_grants():
    from sqlalchemy import Column, MetaData, String, Table
    from sqlalchemy.dialects.postgresql.base import PGDialect

    from sanny_crypto.database import initialize_metadata

    class FakeConnection:
        dialect = PGDialect()

        def __init__(self):
            self.calls = []
            self.scalar_values = [True, False]

        async def run_sync(self, callback, *args):
            self.calls.append(("run_sync", None, None))

        async def scalar(self, statement, params=None):
            self.calls.append(("scalar", str(statement), params))
            return self.scalar_values.pop(0)

        async def execute(self, statement, params=None):
            self.calls.append(("execute", str(statement), params))

    metadata = MetaData()
    Table("market_events", metadata, Column("event_id", String, primary_key=True))
    connection = FakeConnection()

    await initialize_metadata(connection, metadata)

    assert [kind for kind, _, _ in connection.calls] == [
        "run_sync", "scalar", "scalar"
    ]


@pytest.mark.asyncio
async def test_news_repository_can_share_market_database_engine():
    from sanny_crypto.news.storage import SQLAlchemyNewsRepository

    engine = create_database_engine("sqlite+aiosqlite:///:memory:")
    news_repository = SQLAlchemyNewsRepository(
        "sqlite+aiosqlite:///:memory:", engine=engine
    )
    try:
        assert news_repository.engine is engine
        assert news_repository._owns_engine is False
    finally:
        await news_repository.close()
        await engine.dispose()


@pytest.mark.asyncio
async def test_paper_backfill_checkpoint_metadata_is_backend_only_under_postgres():
    from sqlalchemy.dialects.postgresql.base import PGDialect

    from sanny_crypto.database import initialize_metadata
    from sanny_crypto.paper.storage import metadata as paper_metadata

    class FakeConnection:
        dialect = PGDialect()

        def __init__(self):
            self.calls = []
            self.scalar_values = iter(
                value
                for _ in paper_metadata.sorted_tables
                for value in (True, False)
            )

        async def run_sync(self, callback, *args):
            self.calls.append(("run_sync", None, None))

        async def scalar(self, statement, params=None):
            self.calls.append(("scalar", str(statement), params))
            return next(self.scalar_values)

        async def execute(self, statement, params=None):
            self.calls.append(("execute", str(statement), params))

    checkpoint_table = paper_metadata.tables["paper_backfill_checkpoints"]
    assert checkpoint_table.primary_key.columns.keys() == ["job_name"]
    assert checkpoint_table.c.expected_timestamps_ms.nullable is False

    connection = FakeConnection()
    await initialize_metadata(connection, paper_metadata)

    table_checks = [
        params for kind, _, params in connection.calls
        if kind == "scalar" and params
        and params.get("table_name") == "paper_backfill_checkpoints"
    ]
    assert table_checks == [
        {"schema_name": "public", "table_name": "paper_backfill_checkpoints"},
        {"schema_name": "public", "table_name": "paper_backfill_checkpoints"},
    ]
    assert not [
        statement for kind, statement, _ in connection.calls
        if kind == "execute" and statement
    ]


@pytest.mark.asyncio
async def test_postgres_checkpoint_metadata_rls_grants_and_restart():
    import os

    from sqlalchemy import text

    from sanny_crypto.database import initialize_metadata
    from sanny_crypto.paper.storage import metadata as paper_metadata
    from sanny_crypto.paper.storage import paper_backfill_checkpoints

    database_url = os.getenv("TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("TEST_POSTGRES_URL is not configured for disposable PostgreSQL integration")

    engine = create_database_engine(database_url)
    try:
        async with engine.begin() as connection:
            await initialize_metadata(connection, paper_metadata)
            await connection.execute(
                paper_backfill_checkpoints.insert().values(
                    job_name="probe-day",
                    fingerprint_version=1,
                    expected_count=2,
                    timestamp_digest="a" * 64,
                    expected_timestamps_ms=[123, 456],
                    updated_at_ms=789,
                )
            )
            rls_enabled = await connection.scalar(text(
                "SELECT relrowsecurity FROM pg_class "
                "WHERE oid = to_regclass('public.paper_backfill_checkpoints')"
            ))
            assert rls_enabled is True
            for role in ("anon", "authenticated"):
                has_select = await connection.scalar(text(
                    "SELECT has_table_privilege(:role_name, "
                    "'public.paper_backfill_checkpoints', 'SELECT')"
                ), {"role_name": role})
                assert has_select is False
            public_acl = await connection.scalar(text(
                "SELECT EXISTS (SELECT 1 FROM pg_class c "
                "CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl, "
                "acldefault('r', c.relowner))) a "
                "WHERE c.oid = to_regclass('public.paper_backfill_checkpoints') "
                "AND a.grantee = 0 AND a.privilege_type = 'SELECT')"
            ))
            assert public_acl is False

        # A second independent startup transaction must preserve the actual row.
        async with engine.begin() as connection:
            await initialize_metadata(connection, paper_metadata)
            saved = (await connection.execute(
                paper_backfill_checkpoints.select().where(
                    paper_backfill_checkpoints.c.job_name == "probe-day"
                )
            )).mappings().one()
            assert saved["expected_timestamps_ms"] == [123, 456]
            assert saved["timestamp_digest"] == "a" * 64
    finally:
        async with engine.begin() as connection:
            await connection.execute(text(
                "DROP TABLE IF EXISTS public.paper_backfill_checkpoints"
            ))
        await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_checkpoint_json_storage_growth_projection():
    import hashlib
    import os

    from sqlalchemy import text

    from sanny_crypto.database import initialize_metadata
    from sanny_crypto.paper.storage import metadata as paper_metadata
    from sanny_crypto.paper.storage import paper_backfill_checkpoints

    database_url = os.getenv("TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("TEST_POSTGRES_URL is not configured for disposable PostgreSQL integration")

    pairs = [f"pair{index:03d}_jpy" for index in range(43)]
    intervals = (("1min", 60_000, 1_440), ("5min", 300_000, 288), ("15min", 900_000, 96))
    base_ms = 1_800_000_000_000
    rows = []
    total_timestamps = 0
    for pair in pairs:
        for interval, step_ms, count in intervals:
            timestamps = [base_ms + index * step_ms for index in range(count)]
            digest = hashlib.sha256(
                ",".join(str(value) for value in timestamps).encode("ascii")
            ).hexdigest()
            rows.append({
                "job_name": f"bench-{pair}-{interval}",
                "fingerprint_version": 1,
                "expected_count": count,
                "timestamp_digest": digest,
                "expected_timestamps_ms": timestamps,
                "updated_at_ms": base_ms,
            })
            total_timestamps += count

    engine = create_database_engine(database_url)
    try:
        async with engine.begin() as connection:
            await initialize_metadata(connection, paper_metadata)
            baseline_relation_bytes = int(await connection.scalar(text(
                "SELECT pg_total_relation_size('public.paper_backfill_checkpoints')"
            )))
            await connection.execute(paper_backfill_checkpoints.insert(), rows)
            measured = (await connection.execute(text(
                "SELECT COUNT(*) AS rows, "
                "SUM(json_array_length(expected_timestamps_ms)) AS timestamps, "
                "SUM(pg_column_size(expected_timestamps_ms)) AS json_bytes "
                "FROM public.paper_backfill_checkpoints "
                "WHERE job_name LIKE 'bench-pair%'"
            ))).mappings().one()
            relation_delta_bytes = int(await connection.scalar(text(
                "SELECT pg_total_relation_size('public.paper_backfill_checkpoints')"
            ))) - baseline_relation_bytes
            assert measured["rows"] == 43 * 3
            assert measured["timestamps"] == total_timestamps == 78_432
            daily_bytes = int(measured["json_bytes"])
            annual_bytes = daily_bytes * 365
            annual_relation_bytes = relation_delta_bytes * 365
            print(
                "CHECKPOINT_STORAGE_BENCHMARK "
                f"rows_per_day={measured['rows']} "
                f"timestamps_per_day={total_timestamps} "
                f"json_bytes_per_day={daily_bytes} "
                f"relation_delta_bytes_per_day={relation_delta_bytes} "
                f"projected_json_mib_per_year={annual_bytes / (1024 ** 2):.2f} "
                f"projected_relation_delta_mib_per_year={annual_relation_bytes / (1024 ** 2):.2f}"
            )
            await connection.execute(
                paper_backfill_checkpoints.delete().where(
                    paper_backfill_checkpoints.c.job_name.like("bench-pair%")
                )
            )
    finally:
        await engine.dispose()
