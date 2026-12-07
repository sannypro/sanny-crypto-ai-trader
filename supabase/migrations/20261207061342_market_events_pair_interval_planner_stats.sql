-- Extended statistics for correlated pair and candle-interval filters.
-- This improves planner selectivity estimates for candle-history DISTINCT ON queries.
CREATE STATISTICS IF NOT EXISTS public.market_events_pair_interval_stats
  (mcv, dependencies, ndistinct)
  ON pair, (payload ->> 'interval')
  FROM public.market_events;

ANALYZE public.market_events;
