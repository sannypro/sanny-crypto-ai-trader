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
    url = url.set(query=query)

    connect_args = {}
    if sslmode is not None:
        connect_args["ssl"] = sslmode
    elif ssl_option is not None:
        connect_args["ssl"] = ssl_option
    elif (url.host or "").endswith(".pooler.supabase.com"):
        # GitHub-hosted runners are IPv4 and use the Supavisor session pooler.
        connect_args["ssl"] = "require"

    options = {"pool_pre_ping": True}
    if connect_args:
        options["connect_args"] = connect_args
    if (url.host or "").endswith(".pooler.supabase.com"):
        # Supavisor session capacity is shared by overlapping Render instances
        # and other project workers. Production returned ECHECKOUTTIMEOUT while
        # two app sessions were active, so cap each process at one reusable
        # session. During a rolling deploy, old and new instances then use at
        # most two sessions combined; concurrent app work queues locally.
        options.update({
            "pool_size": 1,
            "max_overflow": 0,
            "pool_timeout": 90,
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
