# Phase 6.2 — News Intelligence Engine

## Purpose

Build a provider-neutral, auditable news intake layer for short-term crypto risk monitoring. It is not a sentiment-based trading strategy and does not establish truth.

## Source selection and limits

Initial configured RSS endpoints: Cointelegraph (https://cointelegraph.com/rss), CoinDesk (https://www.coindesk.com/arc/outboundfeeds/rss/) and The Block (https://www.theblock.co/rss.xml). Public feed availability was checked during implementation; sources can change feeds, throttle automated clients or impose terms on reuse. Publisher terms apply. Each source can fail independently without aborting the other source ingestions. Configure or remove feeds through NEWS_FEEDS.

Bitbank's official API documentation points to its service-announcement page at https://blog.bitbank.cc/tag/service. This phase does not assume that page is an RSS feed; add it only after validating a documented feed format or stable official API.

## Stored provenance and deduplication

Each article preserves source ID/name, configured-feed provenance, canonical URL, nullable publication time, first-seen/fetch time, title and cleaned summary, stable article hash, and a title-based duplicate-group hash. Duplicate canonical article URLs are ignored by persistence. The same story syndicated under distinct URLs may share a duplicate-group hash but remains a separate stored source record. This is a candidate grouping signal, not proof of corroboration.

## Deterministic triage

Rule-based labels identify a coarse event category, impact tier, sentiment and explicitly matched asset symbols. Freshness buckets: fresh <= 1 hour; recent <= 6 hours; stale > 6 hours; unknown when missing; future_dated when more than five minutes ahead of ingestion. These are display/triage buckets, not calibrated market-impact estimates. No source is labelled factually verified.

Phrase matching has false positives and false negatives; generic tickers can be ambiguous; an article may mention an asset without affecting its price; negative sentiment does not imply a short signal; an absent label does not mean the event is safe.

## Endpoints

- POST /api/v1/news/ingest: fetch configured feeds and persist new articles. Repeated refreshes are rate-limited by a configurable cooldown (default 60 seconds).
- GET /api/v1/news/articles?limit=50: list recent stored articles.
- GET /api/v1/news/articles?asset=BTC&impact=high: filter by matched symbol and impact tier.

Ingestion is manually triggered; no background polling is enabled. Feed retrieval has a timeout, a 1 MB payload ceiling, a per-feed item limit and a fixed configured source list. Only HTTPS URLs without embedded credentials are accepted, and redirects must remain on the same HTTPS host. No arbitrary URL parameter is exposed.

## No-trade implications for later stages

A stale/missing/unsupported publication timestamp, a high-impact item from only one source, contradictory reports, or a feed failure must not be converted into a confident directional signal. High-impact headlines should raise risk flags and trigger corroboration/cooldown; deterministic market and liquidity gates remain authoritative. Gemini may later summarize/classify, but cannot override deterministic risk gates.

## Testing

Tests cover RSS/Atom parsing, URL canonicalization, oversized feed rejection, duplicate persistence, independent per-feed failure, asset mention detection, event category/impact/sentiment rules, timestamp freshness, refresh cooldown and API validation. Unit tests do not guarantee external feed uptime or grant rights to republish feed content.
