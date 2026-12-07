# Stage 2.23 — Bitbank stream backpressure and event prioritization

**Date:** 2026-12-07  
**Status:** implementation under CI validation; production validation pending.

## Production evidence

After Stage 2.22 deployed successfully, Render reported a connected Bitbank public stream but a saturated 1,000-event queue. Between 08:21:35 and 08:36:47 UTC, cumulative dropped messages increased from 834 to 27,953. The latest health sample showed 40 ticker pairs, 579 ticker events, 9 transaction pairs, 11 transaction events, and zero ingestion exceptions. Maximum receive age reached 963 seconds for ticker and 890 seconds for transactions.

This shows that a connected socket did not imply a healthy ingestion pipeline. The prior single FIFO let high-frequency ticker snapshots occupy the same bounded queue as transaction events while the consumer serialized persistence through the shared database write gate.

## Change

- Coalesce pending ticker snapshots by pair; only the newest unprocessed snapshot for a pair remains queued.
- Keep transactions in a separate bounded FIFO so ticker bursts cannot evict them.
- Prefer transactions while limiting the consecutive transaction burst to 32, so ticker state still receives service.
- Keep both queues bounded. If the transaction queue itself saturates, drop the oldest transaction explicitly and increment a dedicated counter; this remains a visible data-loss condition requiring follow-up.
- Preserve the existing event normalization, persistence, quality gates, and paper-only trading behavior.
- Split stream health counters into coalesced ticker snapshots, dropped ticker snapshots, and dropped transactions.

## Validation gates

- Unit tests prove ticker latest-value coalescing, transaction isolation from ticker floods, explicit transaction overflow accounting, and bounded fairness.
- GitHub Actions must pass before merge.
- After Render deployment, compare queue size, coalesced ticker count, dropped transaction count, ticker/transaction freshness, and ingest failures for at least 15 minutes.
- Production success requires the transaction drop counter to remain zero and queue/freshness metrics to recover; a connected socket alone is insufficient.

