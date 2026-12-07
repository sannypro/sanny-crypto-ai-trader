"""News refresh orchestration, provenance, deduplication and rule-based triage."""
import asyncio
import hashlib
import time
from urllib.parse import urlsplit

from sanny_crypto.news.classifier import classify_event, duplicate_group_id, freshness_status
from sanny_crypto.news.feeds import NewsFeedClient, parse_feed
from sanny_crypto.news.models import NewsArticle, NewsIngestResponse, NewsSource, NewsSourceStatus
from sanny_crypto.news.storage import NewsRepository

_SOURCE_NAMES = {"cointelegraph": "Cointelegraph", "coindesk": "CoinDesk", "theblock": "The Block"}


class NewsRefreshCooldownError(Exception):
    def __init__(self, retry_after_seconds: int) -> None:
        self.retry_after_seconds = max(1, retry_after_seconds)
        super().__init__(f"News refresh is cooling down; retry in {self.retry_after_seconds} seconds.")


def parse_sources(raw: str) -> list[NewsSource]:
    sources: list[NewsSource] = []
    seen: set[str] = set()
    for item in raw.split(";"):
        entry = item.strip()
        if not entry:
            continue
        if "=" not in entry:
            raise ValueError("NEWS_FEEDS entries must use source_id=https://feed-url format.")
        source_id, url = (part.strip() for part in entry.split("=", 1))
        host = urlsplit(url).hostname or ""
        if source_id in seen:
            raise ValueError(f"Duplicate news source id: {source_id}")
        if urlsplit(url).scheme.lower() != "https" or not host:
            raise ValueError(f"News source {source_id} must use a valid HTTPS feed URL.")
        name = _SOURCE_NAMES.get(source_id, source_id.replace("_", " ").replace("-", " ").title())
        sources.append(NewsSource(source_id=source_id, name=name, feed_url=url))
        seen.add(source_id)
    return sources


class NewsIntelligenceService:
    def __init__(self, repository: NewsRepository, feed_client: NewsFeedClient, sources: list[NewsSource], *, max_items_per_feed: int = 40, max_feed_bytes: int = 1_000_000, refresh_cooldown_seconds: int = 60) -> None:
        self.repository = repository
        self.feed_client = feed_client
        self.sources = sources
        self.max_items_per_feed = max_items_per_feed
        self.max_feed_bytes = max_feed_bytes
        self.refresh_cooldown_seconds = refresh_cooldown_seconds
        self._refresh_lock = asyncio.Lock()
        self._last_refresh_monotonic: float | None = None

    async def refresh(self) -> NewsIngestResponse:
        async with self._refresh_lock:
            now_monotonic = time.monotonic()
            if self._last_refresh_monotonic is not None:
                remaining = self.refresh_cooldown_seconds - (now_monotonic - self._last_refresh_monotonic)
                if remaining > 0:
                    raise NewsRefreshCooldownError(int(remaining) + 1)
            self._last_refresh_monotonic = now_monotonic
            return await self._refresh_feeds()

    async def _refresh_feeds(self) -> NewsIngestResponse:
        started = int(time.time() * 1000)
        statuses: list[NewsSourceStatus] = []
        total_fetched = total_inserted = total_duplicates = 0
        for source in self.sources:
            fetched_at = int(time.time() * 1000)
            try:
                content = await self.feed_client.fetch(str(source.feed_url))
                entries = parse_feed(content, max_items=self.max_items_per_feed, max_bytes=self.max_feed_bytes)
                articles: list[NewsArticle] = []
                for entry in entries:
                    category, impact, sentiment, assets = classify_event(entry.title, entry.summary)
                    article_id = hashlib.sha256(entry.url.encode("utf-8")).hexdigest()
                    articles.append(NewsArticle(
                        article_id=article_id, duplicate_group_id=duplicate_group_id(entry.title),
                        source_id=source.source_id, source_name=source.name,
                        title=entry.title, summary=entry.summary, url=entry.url,
                        published_at_ms=entry.published_at_ms, first_seen_at_ms=fetched_at,
                        fetched_at_ms=fetched_at, event_category=category, impact=impact,
                        sentiment=sentiment, asset_symbols=assets,
                        freshness=freshness_status(entry.published_at_ms, now_ms=fetched_at),
                    ))
                batch_writer = getattr(self.repository, "append_many", None)
                if callable(batch_writer):
                    inserted = await batch_writer(articles)
                    duplicates = len(entries) - inserted
                else:
                    # Keep the protocol fallback for third-party/test repositories
                    # that implement only the original single-article operations.
                    inserted = duplicates = 0
                    for article in articles:
                        if await self.repository.append(article):
                            inserted += 1
                        else:
                            # Existing articles still need their last-seen timestamp
                            # refreshed so the News Guard measures feed ingestion.
                            await self.repository.touch_fetched_at(
                                article.article_id, fetched_at
                            )
                            duplicates += 1
                statuses.append(NewsSourceStatus(
                    source_id=source.source_id, source_name=source.name, ok=True,
                    fetched_count=len(entries), inserted_count=inserted,
                    duplicate_count=duplicates, fetched_at_ms=fetched_at,
                ))
                total_fetched += len(entries)
                total_inserted += inserted
                total_duplicates += duplicates
            except Exception as exc:
                statuses.append(NewsSourceStatus(
                    source_id=source.source_id, source_name=source.name, ok=False,
                    error=f"{type(exc).__name__}: {str(exc)[:240]}", fetched_at_ms=fetched_at,
                ))
        completed = int(time.time() * 1000)
        return NewsIngestResponse(
            started_at_ms=started, completed_at_ms=completed, sources=statuses,
            fetched_count=total_fetched, inserted_count=total_inserted,
            duplicate_count=total_duplicates,
            failed_source_count=sum(1 for status in statuses if not status.ok),
        )

    async def list_recent(self, *, limit: int = 50, asset: str | None = None, impact: str | None = None) -> list[NewsArticle]:
        return await self.repository.list_recent(limit=limit, asset=asset, impact=impact)
