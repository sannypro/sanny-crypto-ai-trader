# Phase 3 — Market Data Engine

## Responsibilities

Phase 3 creates one canonical ingestion path for exchange REST responses and Socket.IO events. It does not create trading signals and cannot submit exchange orders.

## Canonical event contract

Every event stores:
- stable SHA-256 event identity;
- exchange, pair, event type, and source;
- exchange event timestamp in Unix milliseconds;
- local receive timestamp in Unix milliseconds;
- optional exchange sequence ID;
- normalized JSON payload with decimal values serialized as strings.

## Data-quality controls

- duplicate event-ID suppression;
- event-age checks for live ticker, trade, and order-book data;
- future timestamp rejection with a small clock-skew tolerance;
- per-pair/per-event monotonic timestamp checks;
- monotonic order-book sequence checks when sequence IDs are present;
- historical candle ingestion bypasses live freshness limits.

A rejected event is counted and is not written as accepted market data.

## Candle aggregation

Executed trades update in-memory OHLCV accumulators for 1-minute, 5-minute, and 15-minute intervals. When a new bucket begins, the previous bucket is marked closed. Missing intervals are not fabricated. Aggregates are persisted as normalized candle events.

## Persistent storage

SQLAlchemyMarketEventRepository stores append-only events in SQLite for local development and accepts PostgreSQL async URLs in hosted deployments. Event IDs are primary keys and duplicate inserts are idempotently ignored. Configure DATABASE_URL for managed PostgreSQL.

The event table is a raw normalized event log, not yet a full analytical warehouse. Retention, partitioning, and materialized candle tables are future work.

## API

- GET /api/v1/market-data/status
- GET /api/v1/market-data/events?limit=100&pair=btc_jpy&event_type=ticker

Existing Bitbank REST routes now feed the same ingestion processor before returning the exchange response.

## Optional stream ingestion

Set MARKET_DATA_STREAM_ENABLED=true and configure MARKET_DATA_PAIRS=btc_jpy,eth_jpy to start a background public stream consumer. The default is disabled. The consumer subscribes to ticker and transaction rooms and uses the Socket.IO client's reconnection behavior plus a worker-level reconnect loop.

## Test scope and current limitations

CI uses synthetic HTTP/Socket.IO payloads and SQLite in-memory persistence. This proves the transformations and storage behavior in tests; it does not prove uninterrupted live exchange connectivity, deployment database availability, or trading profitability. Depth-diff reconstruction and a sequence-aware local order book remain deferred.
