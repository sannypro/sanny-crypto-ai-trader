# Phase 6.4 — Order-Book Microstructure and Execution-Cost Research

## Inputs

Bitbank's unauthenticated public depth endpoint returns asks/bids as price/amount levels, a publication timestamp in Unix milliseconds, and a sequenceId. Its public API documentation notes snapshots can contain up to 200 levels per side and that circuit-break modes may expose crossed levels and out-of-range quantity fields. The implementation treats crossed/locked snapshots as unsafe rather than inferring a fair market.

## Measurements

For each eligible JPY spot pair in the market scanner shortlist:
- best bid/ask and midpoint spread in basis points;
- bid and ask quote-notional depth inside 10, 25 and 50 bps of midpoint;
- 25 bps order-book imbalance, calculated as (bid depth minus ask depth) divided by total depth;
- simulated buy and sell execution for a requested JPY quote notional by consuming asks/bids in price order;
- full-fill ratio and estimated average-price slippage relative to midpoint;
- snapshot age and sequence identifier;
- mismatch between current scanner ticker midpoint and depth snapshot midpoint.

Sell-side simulation estimates the cost to exit spot inventory, not a short sale. No order is sent or placed.

## Conservative gates

Initial guardrails are 15 seconds maximum snapshot age, 40 bps maximum estimated slippage and 50 bps maximum ticker/book midpoint dislocation. They are engineering defaults, not optimized trading parameters. Missing timestamp, stale/future snapshot, one-sided book, crossed/locked book, insufficient depth for the requested quote notional, dislocated ticker/book midpoints, or excessive estimated slippage marks the snapshot rejected or unavailable.

## API

GET /api/v1/microstructure/bitbank/jpy?notional_jpy=10000&limit=10

Only scanner-eligible JPY pairs are inspected, with a hard maximum of 20 depth requests and concurrency capped at three. The response distinguishes ready, rejected and unavailable snapshots and returns explicit flags.

## Limitations

A snapshot is point-in-time and does not guarantee executable liquidity. Orders can cancel, prices can move, queue priority and latency matter, and actual fills can be partial or absent. Visible depth can be incomplete; Bitbank documents out-of-range/circuit-break quantities separately. Snapshot-derived slippage excludes fees and real latency, which later backtests must add. Public depth data is not a complete global market view or a reliable measure of whale intent.

## Safety

Read-only public endpoints only. No account, private order, cancel or live order functionality is involved. Ingested snapshots are retained by the existing market-data pipeline when the timestamp is present. All trade-entry logic remains out of scope.
