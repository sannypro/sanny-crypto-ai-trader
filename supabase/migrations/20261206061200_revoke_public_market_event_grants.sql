-- The market data API is served through the application backend.
-- RLS is intentionally enabled without client policies; remove inherited table
-- grants as an additional least-privilege boundary for public client roles.
REVOKE ALL PRIVILEGES ON TABLE public.market_events FROM anon, authenticated;
