# Phase 6.1 — Crypto Volatility & Short-Term Risk Research

Research baseline: 2026-12-04
Project constraints: Bitbank spot first, capital below USD 1,000, paper mode only, no live order execution in this phase.

## Executive conclusion

A short-horizon crypto system must treat volatility, liquidity, spread, information shocks, and execution costs as a single risk problem. A price pattern that looks attractive on candles can become untradeable when spreads widen, the book thins, news is stale or contradictory, or the market is undergoing a rapid cross-asset selloff.

There is no defensible way to guarantee zero losses. The engineering objective is therefore to reject trades with insufficient evidence, cap exposure and loss when a trade is permitted, and prove the strategy's net performance out of sample before any live deployment is considered.

## Why crypto prices move sharply

### 1. New information and macro announcements

Monetary policy, inflation, employment, central-bank communication, regulation, exchange incidents, security breaches, listings/delistings, protocol failures and major issuer events can change expectations quickly. Intraday research finds that selected macroeconomic announcements—especially US monetary policy news—can raise crypto volatility, trading volume and bid-ask spreads around release times. Reactions may begin before publication, so a filter must consider scheduled-event windows as well as post-publication headlines.

### 2. Leverage and forced liquidation feedback

Crypto derivatives can amplify a directional move: falling prices can trigger forced position closures, which create additional market orders and further price pressure. This project starts with spot trading and must not infer actual liquidation volume from spot candles. Without a verified derivatives/liquidation feed, the engine may label only a volatility/volume shock proxy, never a confirmed liquidation cascade.

### 3. Liquidity gaps and order-book fragility

Displayed best bid/ask prices do not describe the full execution cost. A shallow book, wide spread, rapid quote cancellation or imbalanced depth can make marketable orders expensive. Depth and trade flow must be measured at multiple levels and refreshed; one snapshot is not a reliable guarantee of executable liquidity. Research on intraday crypto liquidity finds order-book variation is relevant to trading costs and timing.

### 4. Cross-asset contagion and benchmark moves

Crypto and traditional risk assets can become more connected during stress. Spillovers between crypto and financial markets rise during turbulent periods, and crypto-to-crypto sentiment can propagate across assets. Bitcoin should therefore act as a market-wide risk reference for altcoin spot selection, but correlation must be measured over rolling windows and should not be assumed constant.

### 5. Sentiment, narratives and social amplification

News and social media are different data channels. Recent cross-asset sentiment research finds news sentiment can have stronger and broader spillovers than social sentiment, with Bitcoin often acting as a key transmitter. Sentiment can also be noisy, manipulated, duplicated, or based on unverified claims. Social posts must never be treated as confirmed facts.

### 6. Market-specific supply and protocol events

Token unlocks, vesting, large transfers, exchange listing changes, chain outages, bridge exploits, governance proposals and protocol upgrades can create asset-specific shocks. The system should distinguish confirmed issuer/exchange announcements from rumors and assign source reliability and freshness.

## Evidence and engineering implications

| Driver | Evidence/data needed | Initial bot response |
|---|---|---|
| Scheduled macro event | Official economic calendar, release timestamp, expected/actual values | Pre-event no-entry window; post-event wait for spread/volatility normalization |
| Breaking news | Timestamped source, asset/entity mapping, confirmation status | Freeze new entries on high-impact or uncertain event |
| Sudden volatility | 1m/5m realized volatility, ATR expansion, return shock | Volatility circuit breaker |
| Liquidity deterioration | Spread, depth within price bands, book update age | Reject if spread/depth/executable cost exceeds limits |
| Abnormal trade flow | Trade count, buy/sell aggressor volume, volume z-score | Flag shock; do not treat as directional proof alone |
| BTC market shock | BTC return/volatility, rolling cross-asset correlation | Pause or tighten altcoin eligibility |
| Token event | Official listing/unlock/security/protocol announcement | Asset-specific cooldown and risk flag |
| Data quality issue | Timestamp freshness, sequence gaps, missing snapshots | Fail closed: no new entry |

## Required measurements

### Price and volatility
- Log returns at 1m, 5m and 15m.
- Rolling realized volatility and robust shock scores using only prior observations.
- ATR percentage and short/long volatility ratio.
- Gap and candle-range expansion; distinguish completed candles from live candles.

### Liquidity and execution
- Best bid/ask spread in basis points.
- Depth within 10/25/50 bps of mid-price on each side.
- Estimated market impact for the proposed notional using the visible book.
- Order-book age, sequence continuity and update rate.
- Realized slippage in paper execution compared with the decision-time book.

### Volume and flow
- Volume ratio versus prior-window baseline, excluding the current candle.
- Trade count and average trade size.
- Aggressor buy/sell volume imbalance, where source semantics are verified.
- Repeated burst detection with deduplication.

### Cross-asset context
- BTC 1m/5m shock state.
- Rolling return correlation and downside co-movement.
- Market-wide breadth: fraction of monitored pairs positive/negative over a common window.
- Do not use a single fixed correlation estimate across all regimes.

### News and event intelligence
- Source identity, publication time, first-seen time and ingestion time.
- Asset/entity mapping and event category.
- Duplicate/syndicated story detection.
- Source reliability tier and corroboration count.
- Sentiment and impact are separate fields; sentiment alone must not determine trade direction.
- Distinguish confirmed facts, analyst interpretation, rumor and social-media claims.

## Proposed no-trade / circuit-breaker conditions

These are initial research hypotheses, not production thresholds. Calibrate them using Bitbank historical data and paper execution before use.

1. Stale or incomplete market data, missing book side, sequence gap, or clock anomaly: block entries.
2. Spread or estimated market impact above the strategy's maximum cost budget: block entries.
3. Abnormal volatility shock or rapid spread widening: pause new entries and require a cool-down plus normalization.
4. High-impact scheduled macro release: block new entries before the release and until post-release liquidity/volatility normalizes.
5. High-impact confirmed security, exchange, regulatory or token-specific event: asset-specific or market-wide pause.
6. BTC downside shock with rising cross-asset correlation: block or reduce altcoin eligibility.
7. Expected net edge after fees, spread and slippage is not positive with a conservative uncertainty buffer: no trade.
8. Daily loss limit, consecutive-loss limit, or system health breaker reached: stop entries for the defined session/day.
9. Any disagreement between risk engine and strategy engine: risk engine wins; no order.
10. Unknown state is not safe state: fail closed.

## Spot-only observability limits

The initial Bitbank spot adapter exposes tickers, order-book depth, recent transactions and candlesticks. These can support spread, depth, price shock and trade-flow proxies. They do not prove derivatives liquidation, funding-rate stress, open interest, exchange-wide whale holdings, or complete global market depth. Such metrics require separately sourced and validated feeds and must be labelled unavailable until integrated.

## Strategy design principles for the next subphases

- Scan the complete supported Bitbank JPY spot-pair list, not a hard-coded five-asset shortlist.
- Apply market-wide and asset-specific risk gates before calculating entry candidates.
- Rank candidates by expected net edge, liquidity, data quality and risk—not by raw volatility or headline sentiment.
- Use 1m/5m for entry research and 15m for context; avoid treating each timeframe as independent confirmation.
- Include maker/taker fee assumptions, spread, latency and market impact in every backtest.
- Model partial fills, missed fills, price gaps, stale books and no-fill outcomes.
- Prevent look-ahead and survivorship bias; record the universe at each historical timestamp.
- Compare strategies against a no-trade baseline and simple benchmarks.
- Require walk-forward/out-of-sample testing and paper forward testing before any live execution discussion.

## Initial acceptance criteria

Phase 6.1 is a research specification, not a trading strategy. Later implementation must demonstrate:
- deterministic and timestamped risk features;
- reproducible calculations with no future-data leakage;
- explicit unavailable/unknown states;
- test coverage for shock, stale data, thin book and contradictory news;
- cost-aware backtests and paper fills;
- documented false-positive and missed-event analysis.

No strategy may claim guaranteed profit or zero loss.

## Sources

1. Federal Reserve Board researchers, *How Do Cryptocurrencies Price Economic News?* (draft, 20 March 2026): https://users.nber.org/~confer/conf_papers/2387/f238700/f238700.pdf
2. Ben Omrane et al., *Exploring volatility reactions in cryptocurrency markets using intraday macroeconomic news analysis*, International Review of Economics & Finance (October 2025): https://www.sciencedirect.com/science/article/pii/S1059056025006720
3. Angerer, Gramlich and Hanke, *Order Book Liquidity on Crypto Exchanges*, Journal of Risk and Financial Management (27 February 2025): https://www.mdpi.com/1911-8074/18/3/124
4. Sila, Kocenda, Kristoufek and Kukacka, *Good vs. bad volatility in major cryptocurrencies: The dichotomy and drivers of connectedness*, Journal of International Financial Markets, Institutions & Money (October 2024): https://www.sciencedirect.com/science/article/pii/S1042443124001288
5. Iyer and Popescu, IMF Working Paper, *New Evidence on Spillovers Between Crypto Assets and Financial Markets* (29 September 2023): https://www.imf.org/en/publications/wp/issues/2023/09/30/new-evidence-on-spillovers-between-crypto-assets-and-financial-markets-539476
6. *Sentiment spillovers from news and social media in cryptocurrency markets*, Journal of International Financial Markets, Institutions & Money (July 2026): https://www.sciencedirect.com/science/article/pii/S1042443126000739
7. Bitbank official public API documentation: https://github.com/bitbankinc/bitbank-api-docs/blob/master/public-api.md

## Phase 6 sequence

- 6.1: volatility, news, liquidity and contagion research specification — this document.
- 6.2: timestamped event/news intelligence contracts, source provenance and stale/duplicate handling.
- 6.3: all-pair spot market scanner and candidate ranking.
- 6.4: spread, depth, imbalance and estimated execution-cost engine.
- 6.5: short-horizon strategy research with explicit no-trade decisions.
- 6.6: portfolio-level risk gates and capital protection.
- 6.7: cost-aware backtest and stress tests.
- 6.8: walk-forward selection and paper-trading acceptance gates.
