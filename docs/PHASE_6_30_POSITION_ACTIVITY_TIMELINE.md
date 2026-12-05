# Phase 6.30 — Position activity timeline

## Goal

Make paper position management easier to understand from the read-only dashboard. The timeline brings together recent ledger BUY/SELL fills and the latest position-manager HOLD/SELL/BLOCKED actions.

## Dashboard behavior

- Reads recent filled orders from the existing authenticated paper portfolio endpoint.
- Reads the latest management pass from the authenticated scheduler status endpoint.
- Displays pair, action, timestamp, reason, mark price, effective stop, exit quantity, remaining quantity and simulated fill price when those fields are available.
- Explains common manager reasons such as no exit level triggered, stop-loss, trailing-stop, take-profit and partial take-profit.
- Escapes dynamic text before inserting it into the dashboard.
- Does not call the paper `/manage` or `/execute` endpoints. The dashboard remains read-only.

## Data and retention limits

Recent BUY/SELL fills come from the persistent paper ledger. HOLD/BLOCKED/manager action rows come from `scheduler.last_result`, which is the most recent scheduler snapshot. The current implementation does not create a durable historical record for every HOLD check; after a newer scheduler pass or process restart, an older HOLD snapshot may no longer be available. The UI labels this limitation rather than implying that the timeline is a complete event history.

No database schema or trading/risk behavior changes are introduced in this phase. The paper scheduler continues to own position management, and this dashboard feature never initiates a management pass.

## Safety invariants

- `TRADING_MODE=paper`
- `LIVE_TRADING_ENABLED=false`
- No exchange order endpoint is called.
- No BUY/SELL action is initiated by the dashboard.
- Existing ledger accounting, stop/target rules, worker lease and scheduler cadence are unchanged.

## Verification

The dashboard source test checks the timeline container, manager-result rendering, reason mappings, stop/remaining-quantity fields and absence of dashboard calls to `/manage` or `/execute`. CI must pass before this phase is treated as verified. Deployment and live dashboard rendering require a separate production check.
