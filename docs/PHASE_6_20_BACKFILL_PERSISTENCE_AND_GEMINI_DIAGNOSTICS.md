# Phase 6.20 — Persisted backfill verification and Gemini diagnostics

## Backfill correctness

Production verification showed that the previous runner could complete a historical candle task when ingestion reported duplicate rows, without independently checking that the requested pair/timeframe/day existed in persistent storage.

The worker now checks exact UTC-day scope, pair and interval, rejects repeated timestamps in one response, and compares the returned unique candle count with persistent event-store coverage. A legacy completed checkpoint with no stored coverage is eligible for retry after the normal retry interval. Bitbank's date-keyed candle refresh/backfill uses UTC calendar dates.

This phase does not reduce readiness thresholds, bypass the one-hour entry interval, force paper orders, or enable live trading.

## Gemini diagnostics

The Gemini interpreter now keeps bounded, non-sensitive diagnostics when the primary model fails but Flash-Lite fallback succeeds. The private assessment may retain only the primary exception type and HTTP status. It does not retain provider response bodies, raw error text, prompts, or API credentials.

The GitHub Actions paper report surfaces the primary failure code alongside the model actually used. Primary errors remain diagnostic only; successful fallback does not authorize a trade. The independent Python, walk-forward, market-data, microstructure and portfolio-risk gates are unchanged.

## Verification gates

- Regression test: completed task with no persisted candle coverage is retried and remains partial.
- Storage test: persisted candle counts are filtered by pair, interval and UTC-day bounds.
- Gemini test: primary 503 followed by successful Flash-Lite fallback retains only safe failure metadata.
- Autonomy test: safe diagnostics reach the pair assessment without changing the execution gate.
- Ruff and the full pytest suite must pass before merge.
- After deployment, verify actual multi-timeframe historical coverage and inspect the next naturally due Gemini decision. No forced analysis cycle or paper trade is required.

Keep `TRADING_MODE=paper` and `LIVE_TRADING_ENABLED=false`.
