# Phase 2 — Bitbank public market-data integration

## Supported REST data

The adapter uses Bitbank's unauthenticated public REST host, https://public.bitbank.cc.

- GET /{pair}/ticker
- GET /tickers and GET /tickers_jpy
- GET /{pair}/depth
- GET /{pair}/transactions and GET /{pair}/transactions/{YYYYMMDD}
- GET /{pair}/candlestick/{type}/{date}

Candle date format follows Bitbank's API: intraday intervals through 1hour use YYYYMMDD; intervals from 4hour and above use YYYY. Amounts and prices are normalized as Decimal values to avoid float rounding in later risk and accounting calculations.

## Supported HTTP routes

- GET /api/v1/market/bitbank/pairs?quote=JPY
- GET /api/v1/market/bitbank/ticker/{pair}
- GET /api/v1/market/bitbank/depth/{pair}
- GET /api/v1/market/bitbank/transactions/{pair}?date=YYYYMMDD
- GET /api/v1/market/bitbank/candlesticks/{pair}?interval=1min&date=YYYYMMDD

The pairs route is sourced from current tickers, so it only lists pairs that Bitbank returns in its live ticker catalogue. It does not yet expose all product metadata or trading restrictions.

## Public Socket.IO stream

Bitbank documents its public stream as Socket.IO 4.x over Engine.IO v4 at wss://stream.bitbank.cc. It is not treated as a raw WebSocket JSON feed.

This phase supports:
- ticker_{pair}
- transactions_{pair}

The client uses a bounded event queue and re-joins subscribed rooms on reconnection. Queue overflow drops the oldest queued event and increments dropped_messages; consumers should monitor that counter. Depth-diff streaming is intentionally deferred until a snapshot + sequence-aware local order-book implementation can be validated.

## Reliability and safety

- Retries are bounded and only applied to network errors, HTTP 429, and HTTP 5xx responses.
- HTTP 4xx and Bitbank application-level errors are surfaced rather than retried blindly.
- Pair strings are validated before being inserted into request paths.
- Public REST calls do not use API keys, signatures, private endpoints, or trading permissions.
- No order creation, cancellation, balances, or account endpoints are implemented.
- Live trading remains disabled; market-data availability does not imply trading readiness.

## Verification

Tests use HTTPX MockTransport and a fake Socket.IO client. They validate normalization, date formats, API error handling, transient retry behavior, route wiring, and stream event decoding without placing orders or depending on a live exchange session.

## Official references

- https://github.com/bitbankinc/bitbank-api-docs/blob/master/public-api.md
- https://github.com/bitbankinc/bitbank-api-docs/blob/master/public-stream.md
- https://github.com/bitbankinc/bitbank-api-docs/blob/master/pairs.md
