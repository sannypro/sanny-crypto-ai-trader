-- Run this as a standalone, non-transactional statement during a controlled
-- maintenance window. CREATE INDEX CONCURRENTLY cannot run inside a transaction.
-- This partial index covers only closed candles used by historical readiness.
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
