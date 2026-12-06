# Production database security baseline

## Market data access

- `public.market_events` is accessed by the application backend through its server-side database connection.
- Row Level Security remains enabled.
- No client-facing RLS policies are defined for the table, so direct client access is fail-closed.
- Explicit table grants to `anon`, `authenticated`, and `PUBLIC` are revoked across all public-schema tables as defense in depth. Application startup enforces this for every SQLAlchemy-managed table.
- The backend service role retains the permissions required for market-data ingestion and queries.

## Validation

After applying the migration, verify:
- `has_table_privilege('anon', 'public.market_events', 'SELECT')` is false.
- `has_table_privilege('authenticated', 'public.market_events', 'SELECT')` is false.
- `has_table_privilege('service_role', 'public.market_events', 'SELECT')` remains true.
- RLS remains enabled and there are no client policies.
