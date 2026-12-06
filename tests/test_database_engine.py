import pytest

from sanny_crypto.database import create_database_engine


@pytest.mark.asyncio
async def test_supavisor_engine_uses_three_bounded_sessions_per_process():
    engine = create_database_engine(
        "postgresql://user:password@aws-0-example.pooler.supabase.com:6543/postgres"
        "?sslmode=require"
    )
    try:
        pool = engine.sync_engine.pool
        assert pool.size() == 3
        assert pool._max_overflow == 0
    finally:
        await engine.dispose()
