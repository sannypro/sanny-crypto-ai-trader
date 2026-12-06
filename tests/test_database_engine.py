import pytest

from sanny_crypto.database import create_database_engine


@pytest.mark.asyncio
async def test_supavisor_engine_uses_bounded_transaction_pool_without_prepared_statements():
    engine = create_database_engine(
        "postgresql://user:password@aws-0-example.pooler.supabase.com:5432/postgres"
        "?sslmode=require"
    )
    try:
        pool = engine.sync_engine.pool
        assert engine.url.port == 6543
        assert engine.url.query["prepared_statement_cache_size"] == "0"
        connect_args = engine.sync_engine.dialect.create_connect_args(engine.url)[1]
        assert connect_args["statement_cache_size"] == 0
        assert connect_args["prepared_statement_cache_size"] == 0
        assert pool.size() == 1
        assert pool._max_overflow == 0
        assert pool._timeout == 90
    finally:
        await engine.dispose()
