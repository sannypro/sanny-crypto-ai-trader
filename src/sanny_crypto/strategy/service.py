"""Load closed multi-timeframe candles and current news-risk context."""
import asyncio
import time
from typing import Protocol

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.market_data.models import NormalizedMarketEvent
from sanny_crypto.news.models import NewsArticle
from sanny_crypto.strategy.engine import INTERVAL_MS, StrategyResearchEngine
from sanny_crypto.strategy.models import NewsGuardSummary, StrategyResearchResponse


class MarketEventRepository(Protocol):
    async def list_events(self, *, limit: int = 100, pair: str | None = None,
                          event_type: str | None = None) -> list[NormalizedMarketEvent]: ...

    async def list_candle_events(
        self, *, pair: str, interval: str | None = None, limit: int = 12000
    ) -> list[NormalizedMarketEvent]: ...


class NewsRepository(Protocol):
    async def list_recent(self, *, limit: int = 50, asset: str | None = None,
                          impact: str | None = None) -> list[NewsArticle]: ...


class StrategyResearchService:
    def __init__(self, market_repository: MarketEventRepository, news_repository: NewsRepository,
                 engine: StrategyResearchEngine | None = None) -> None:
        self.market_repository = market_repository
        self.news_repository = news_repository
        self.engine = engine or StrategyResearchEngine()

    @staticmethod
    def _news_guard(articles: list[NewsArticle], *, now_ms: int) -> NewsGuardSummary:
        if not articles:
            return NewsGuardSummary(
                state="unavailable", checked_articles=0, high_impact_articles=0,
                flags=["news_feed_not_ingested_or_no_articles_stored"],
            )
        latest_fetch = max(article.fetched_at_ms for article in articles)
        if now_ms - latest_fetch > 60 * 60 * 1000 or latest_fetch > now_ms + 300_000:
            return NewsGuardSummary(
                state="stale", checked_articles=len(articles), high_impact_articles=0,
                flags=["news_ingestion_older_than_one_hour_or_clock_anomaly"],
            )
        high_risk = []
        flags: list[str] = []
        for article in articles:
            if article.impact not in ("high", "critical"):
                continue
            if article.published_at_ms is None:
                if now_ms - article.fetched_at_ms <= 60 * 60 * 1000:
                    high_risk.append(article)
                    flags.append("high_impact_news_publication_time_unknown")
                continue
            age = now_ms - article.published_at_ms
            if -300_000 <= age <= 6 * 60 * 60 * 1000:
                high_risk.append(article)
                flags.append(f"recent_high_impact_news:{article.event_category}")
        if high_risk:
            return NewsGuardSummary(
                state="high_impact_event", checked_articles=len(articles),
                high_impact_articles=len(high_risk), flags=sorted(set(flags)),
            )
        return NewsGuardSummary(
            state="clear", checked_articles=len(articles), high_impact_articles=0,
            flags=["recent_news_ingested_no_high_impact_rule_match"],
        )

    @staticmethod
    def _closed_candle(event: NormalizedMarketEvent, *, now_ms: int) -> AnalysisCandle | None:
        payload = dict(event.payload)
        interval = payload.get("interval")
        duration = INTERVAL_MS.get(interval)
        if duration is None:
            return None
        explicit_closed = payload.get("is_closed")
        if explicit_closed is False:
            return None
        if explicit_closed is True:
            is_closed = True
        elif event.source == "rest_historical":
            timestamp = int(payload.get("timestamp", -1))
            is_closed = timestamp >= 0 and timestamp + duration <= now_ms
        else:
            is_closed = False
        if not is_closed:
            return None
        payload["is_closed"] = True
        try:
            candle = AnalysisCandle.model_validate(payload)
        except Exception:
            return None
        return candle

    async def research(
        self,
        pair: str,
        *,
        limit: int = 200,
        fee_bps_per_side=None,
        fee_source: str = "configured_assumption",
        now_ms: int | None = None,
        preloaded_frames: dict[str, list[AnalysisCandle]] | None = None,
        preloaded_articles: list[NewsArticle] | None = None,
    ) -> StrategyResearchResponse:
        if not 60 <= limit <= 1000:
            raise ValueError("Strategy research lookback must be between 60 and 1000 candles.")
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        normalized_pair = pair.strip().lower()
        frames: dict[str, list[AnalysisCandle]] = {}
        if preloaded_frames is not None:
            # The caller supplies the same normalized, closed, revision-deduplicated
            # repository frames used for the Gemini snapshot. Slice to the research
            # limit so the strategy engine sees the same bounded lookback.
            frames = {
                interval: [
                    candle for candle in preloaded_frames.get(interval, [])
                    if candle.pair == normalized_pair
                    and candle.interval == interval
                    and candle.is_closed is True
                ][-limit:]
                for interval in ("1min", "5min", "15min")
            }
        else:
            candle_reader = getattr(self.market_repository, "list_candle_events", None)
            if callable(candle_reader):
                # Query each timeframe independently. A single LIMIT over the mixed
                # 1m/5m/15m stream is biased toward 1m events and can silently crowd
                # all 15m history out of the result set for active pairs.
                for interval in ("1min", "5min", "15min"):
                    interval_events = await candle_reader(
                        pair=normalized_pair,
                        interval=interval,
                        limit=limit,
                    )
                    revisions: dict[int, tuple[int, AnalysisCandle]] = {}
                    for event in interval_events:
                        candle = self._closed_candle(event, now_ms=now)
                        if candle is None or candle.pair != normalized_pair:
                            continue
                        current = revisions.get(candle.timestamp)
                        if current is None or event.received_at_ms > current[0]:
                            revisions[candle.timestamp] = (event.received_at_ms, candle)
                    frames[interval] = sorted(
                        (item[1] for item in revisions.values()),
                        key=lambda item: item.timestamp,
                    )[-limit:]
            else:
                # Backwards-compatible fallback for lightweight repositories used by
                # integrations and tests that expose only the generic event query.
                events = await self.market_repository.list_events(
                    limit=1000, pair=normalized_pair, event_type="candle"
                )
                revisions: dict[tuple[str, int], tuple[int, AnalysisCandle]] = {}
                for event in events:
                    candle = self._closed_candle(event, now_ms=now)
                    if candle is None or candle.pair != normalized_pair:
                        continue
                    key = (candle.interval, candle.timestamp)
                    current = revisions.get(key)
                    if current is None or event.received_at_ms > current[0]:
                        revisions[key] = (event.received_at_ms, candle)
                for interval in ("1min", "5min", "15min"):
                    candles = [
                        value[1] for key, value in revisions.items() if key[0] == interval
                    ]
                    frames[interval] = sorted(
                        candles, key=lambda item: item.timestamp
                    )[-limit:]
        articles = (
            preloaded_articles
            if preloaded_articles is not None
            else await self.news_repository.list_recent(limit=200)
        )
        guard = self._news_guard(articles, now_ms=now)
        return await asyncio.to_thread(
            self.engine.evaluate,
            normalized_pair,
            frames,
            news_guard=guard,
            fee_bps_per_side=fee_bps_per_side,
            fee_source=fee_source,
            now_ms=now,
        )
