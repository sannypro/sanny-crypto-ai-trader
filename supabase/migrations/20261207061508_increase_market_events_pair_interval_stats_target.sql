-- Keep enough most-common-value combinations for all active pair/interval groups.
ALTER STATISTICS public.market_events_pair_interval_stats
  SET STATISTICS 500;

ANALYZE public.market_events;
