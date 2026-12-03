import pytest

from sanny_crypto.database import create_database_engine
from sanny_crypto.paper.runner import has_walk_forward_history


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
