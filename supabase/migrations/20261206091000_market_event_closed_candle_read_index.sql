-- Concurrently index only closed candle rows so timeframe history scans can
-- use pair + JSON interval + timestamp order without scanning open revisions.
-- This must run outside a transaction; apply as a standalone migration.
CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_market_events_pair_interval_closed_ts_v2
ON public.market_events (
    pair,
    (payload->>'interval'),
    event_timestamp_ms DESC,
    received_at_ms DESC,
    event_id DESC
)
WHERE event_type = 'candle'
  AND (
      source = 'rest_historical'
      OR (payload->>'is_closed')::boolean IS TRUE
  );
