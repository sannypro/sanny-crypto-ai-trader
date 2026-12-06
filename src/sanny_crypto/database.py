"""Database engine setup and private-by-default Supabase table initialization."""

from sqlalchemy import MetaData, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine


def create_database_engine(database_url: str):
    """Create an async SQLAlchemy engine with Supabase pooler/asyncpg compatibility."""
    url = make_url(database_url)
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+asyncpg")

    query = dict(url.query)
    sslmode = query.pop("sslmode", None)
    ssl_option = query.pop("ssl", None)
    is_supavisor = (url.host or "").endswith(".pooler.supabase.com")

    connect_args = {}
    if sslmode is not None:
        connect_args["ssl"] = sslmode
    elif ssl_option is not None:
        connect_args["ssl"] = ssl_option
    elif is_supavisor:
        # Supabase's shared pooler is IPv4-compatible and requires TLS.
        connect_args["ssl"] = "require"

    if is_supavisor:
        # Render and GitHub Actions are separate persistent clients. Session mode
        # reserves a Postgres backend for every idle client and can exhaust the
        # project's small session pool during rolling deploys. Transaction mode
        # shares backends between transactions; this app uses transaction-scoped
        # SET LOCAL only, so it does not depend on session state.
        url = url.set(port=6543)
        # Supavisor transaction mode does not support named prepared statements.
        # Disable both asyncpg's protocol statement cache and SQLAlchemy's cache.
        connect_args["statement_cache_size"] = 0
        query["prepared_statement_cache_size"] = "0"

    url = url.set(query=query)
    options = {"pool_pre_ping": True}
    if connect_args:
        options["connect_args"] = connect_args
    if is_supavisor:
        # A small bounded pool lets independent dashboard API requests run in
        # parallel instead of queueing behind one client connection. Supavisor
        # transaction mode only reserves a Postgres backend while a transaction
        # is executing, so four clients remain bounded without session pinning.
        options.update({
            "pool_size": 4,
            "max_overflow": 0,
            "pool_timeout": 30,
            "pool_use_lifo": True,
        })
    return create_async_engine(url, **options)


async def initialize_metadata(connection: AsyncConnection, metadata: MetaData) -> None:
    """Create storage tables and enable RLS on every PostgreSQL table."""
    await connection.run_sync(metadata.create_all)
    if connection.dialect.name != "postgresql":
        return

    preparer = connection.dialect.identifier_preparer
    for table in metadata.sorted_tables:
        schema = table.schema or "public"
        qualified_name = (
            f"{preparer.quote_schema(schema)}.{preparer.quote(table.name)}"
        )
        rls_enabled = await connection.scalar(
            text(
                """
                SELECT c.relrowsecurity
                FROM pg_class AS c
                JOIN pg_namespace AS n ON n.oid = c.relnamespace
                WHERE n.nspname = :schema_name
                  AND c.relname = :table_name
                """
            ),
            {"schema_name": schema, "table_name": table.name},
        )
        if not rls_enabled:
            await connection.execute(
                text(f"ALTER TABLE {qualified_name} ENABLE ROW LEVEL SECURITY")
            )
        # All public-schema tables are backend-only. RLS without policies is
        # fail-closed, and revoking grants provides a second least-privilege layer.
        # Avoid issuing REVOKE on every restart: even a no-op REVOKE notifies
        # PostgREST to reload its schema cache, which is expensive on this project.
        has_public_grants = await connection.scalar(
            text(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_class AS c
                    JOIN pg_namespace AS n ON n.oid = c.relnamespace
                    CROSS JOIN LATERAL aclexplode(
                        COALESCE(c.relacl, acldefault('r', c.relowner))
                    ) AS acl
                    WHERE n.nspname = :schema_name
                      AND c.relname = :table_name
                      AND (
                          acl.grantee = 0
                          OR acl.grantee IN (
                              SELECT oid FROM pg_roles
                              WHERE rolname IN ('anon', 'authenticated')
                          )
                      )
                )
                """
            ),
            {"schema_name": schema, "table_name": table.name},
        )
        if has_public_grants:
            await connection.execute(
                text(
                    f"REVOKE ALL PRIVILEGES ON TABLE {qualified_name} "
                    "FROM anon, authenticated, PUBLIC"
                )
            )
