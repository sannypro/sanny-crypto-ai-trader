-- Speeds pair/timeframe candle reads and historical readiness counts.
-- The JSON interval expression is part of the leading key so the planner can
-- avoid scanning every candle event for a pair before filtering the timeframe.
CREATE INDEX IF NOT EXISTS ix_market_events_pair_type_interval_ts_received
ON public.market_events (
    pair,
    event_type,
    (payload->>'interval'),
    event_timestamp_ms,
    received_at_ms DESC,
    event_id DESC
)
WHERE event_type = 'candle';
