from unittest.mock import patch

from sanny_crypto.database import create_database_engine


def test_supavisor_engine_uses_bounded_transaction_pool_without_prepared_statements():
    with patch("sanny_crypto.database.create_async_engine") as create_engine:
        engine = object()
        create_engine.return_value = engine

        result = create_database_engine(
            "postgresql://user:password@aws-0-example.pooler.supabase.com:5432/postgres"
            "?sslmode=require"
        )

    assert result is engine
    url = create_engine.call_args.args[0]
    options = create_engine.call_args.kwargs
    assert url.port == 6543
    assert url.query["prepared_statement_cache_size"] == "0"
    assert options["connect_args"]["ssl"] == "require"
    assert options["connect_args"]["statement_cache_size"] == 0
    assert options["pool_size"] == 1
    assert options["max_overflow"] == 0
    assert options["pool_timeout"] == 90
