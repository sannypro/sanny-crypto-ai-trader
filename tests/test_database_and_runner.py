import pytest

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
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_sqlite_engine_remains_supported_for_local_tests(tmp_path):
    engine = create_database_engine(f"sqlite+aiosqlite:///{tmp_path / 'local.db'}")
    try:
        assert engine.sync_engine.url.drivername == "sqlite+aiosqlite"
    finally:
        await engine.dispose()


def test_walk_forward_history_requires_all_three_closed_timeframes():
    enough = {"1min": [1] * 9600, "5min": [1] * 1800, "15min": [1] * 600}
    assert has_walk_forward_history(enough)
    assert not has_walk_forward_history({**enough, "1min": [1] * 9599})
    assert not has_walk_forward_history({**enough, "5min": [1] * 1799})
    assert not has_walk_forward_history({**enough, "15min": [1] * 599})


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
async def test_postgres_metadata_initialization_skips_redundant_rls_ddl():
    from sqlalchemy import Column, MetaData, Table
    from sqlalchemy.dialects.postgresql.base import PGDialect

    from sanny_crypto.database import initialize_metadata

    class FakeConnection:
        dialect = PGDialect()

        def __init__(self):
            self.calls = []

        async def run_sync(self, callback, *args):
            self.calls.append(("run_sync", None, None))

        async def scalar(self, statement, params=None):
            self.calls.append(("scalar", str(statement), params))
            return True

        async def execute(self, statement, params=None):
            self.calls.append(("execute", str(statement), params))

    metadata = MetaData()
    Table("market_events", metadata, Column("event_id", __import__("sqlalchemy").String, primary_key=True))
    connection = FakeConnection()

    await initialize_metadata(connection, metadata)

    assert [kind for kind, _, _ in connection.calls] == ["run_sync", "scalar"]
    assert connection.calls[1][2] == {
        "schema_name": "public",
        "table_name": "market_events",
    }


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

        async def scalar(self, statement, params=None):
            self.calls.append(("scalar", str(statement), params))
            return False

        async def execute(self, statement, params=None):
            self.calls.append(("execute", str(statement), params))

    metadata = MetaData()
    Table("market_events", metadata, Column("event_id", String, primary_key=True))
    connection = FakeConnection()

    await initialize_metadata(connection, metadata)

    assert [kind for kind, _, _ in connection.calls] == [
        "run_sync", "scalar", "execute"
    ]
    assert "ALTER TABLE" in connection.calls[2][1]
    assert "ENABLE ROW LEVEL SECURITY" in connection.calls[2][1]
