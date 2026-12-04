# Phase 6.12.1 — Baseline Verification

Date: 2026-12-04 (UTC)

## Repository and CI

- Repository: sannypro/sanny-crypto-ai-trader
- Phase 6.12 roadmap commit: 86b3a371d7a834ca198aee2f6fb6583ede35ea44
- Zero-trade performance regression test commit: 28ba5c4b9e69500596f0692abfc7c6eadd5e14cb
- CI run 233 for the roadmap commit completed successfully.
- CI run 234 for the new zero-trade regression test was still in progress at the time this baseline was recorded; do not treat it as passed until GitHub reports success.
- Scheduler run 19 completed successfully. The auto-entry cadence gate prevented an early extra entry evaluation; this is expected and does not indicate an execution failure.

## Supabase paper account snapshot

Read-only query results:

- Initial virtual cash: JPY 100,000
- Current virtual cash: JPY 100,000
- Paper orders: 0
- Paper fills: 0
- Open positions: 0
- Decision audit rows: 0

No simulated trade or profit is claimed by this baseline.

## Private audit table controls

Verified directly against PostgreSQL catalog and privilege checks:

- Row Level Security enabled: true
- anon SELECT: false
- authenticated SELECT: false
- PUBLIC SELECT: false
- RLS policies: 0

The application initialization also reapplies the REVOKE for anon, authenticated and PUBLIC on PostgreSQL startup.

## Performance calculation review

The current performance service:

- derives order/fill counts, fees, turnover and realized exit metrics from the persisted paper ledger;
- uses fresh public ticker marks for open positions and rejects missing, stale or future-dated marks;
- computes unrealized P&L from marked position value minus fee-inclusive cost basis;
- computes total P&L from current equity minus initial virtual cash;
- labels win rate and exit statistics as SELL-fill/realized-exit statistics, not completed round trips.

Existing regression tests cover an open marked position, a completed profitable exit including both-side fees, and stale ticker rejection. A new zero-trade flat-account regression test has been added and is awaiting CI verification.

## Next

Complete Phase 6.12.2 by adding partial-exit and loss-side reconciliation tests, then verify the CI run. Keep the existing one-hour auto-entry interval and all risk gates unchanged.
