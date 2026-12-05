import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from sanny_crypto.news.models import NewsSource
from sanny_crypto.news.service import NewsIntelligenceService, NewsRefreshCooldownError
from sanny_crypto.news.storage import SQLAlchemyNewsRepository

FEED = b"""<?xml version='1.0'?><rss version='2.0'><channel><item><title>Bitcoin exchange exploit drains funds</title><link>https://example.com/hack</link><pubDate>Wed, 02 Oct 2002 13:00:00 GMT</pubDate><description>BTC exchange incident</description></item></channel></rss>"""


class FakeFeedClient:
    async def fetch(self, url):
        if "bad" in url:
            raise RuntimeError("feed unavailable")
        return FEED


@pytest.mark.asyncio
async def test_refresh_persists_and_deduplicates_articles():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    repository = SQLAlchemyNewsRepository("sqlite+aiosqlite:///:memory:", engine=engine)
    await repository.initialize()
    sources = [NewsSource(source_id="source_one", name="Source One", feed_url="https://feed.example/rss")]
    service = NewsIntelligenceService(repository, FakeFeedClient(), sources, refresh_cooldown_seconds=0)
    first = await service.refresh()
    second = await service.refresh()
    articles = await service.list_recent(limit=10)
    assert first.inserted_count == 1
    assert second.duplicate_count == 1
    assert len(articles) == 1
    assert articles[0].impact == "high"
    assert articles[0].asset_symbols == ["BTC"]
    assert articles[0].fetched_at_ms == second.sources[0].fetched_at_ms
    assert articles[0].first_seen_at_ms == first.sources[0].fetched_at_ms
    await engine.dispose()


@pytest.mark.asyncio
async def test_refresh_cooldown_prevents_repeated_feed_requests():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    repository = SQLAlchemyNewsRepository("sqlite+aiosqlite:///:memory:", engine=engine)
    await repository.initialize()
    sources = [NewsSource(source_id="source_one", name="Source One", feed_url="https://feed.example/rss")]
    service = NewsIntelligenceService(repository, FakeFeedClient(), sources, refresh_cooldown_seconds=60)
    await service.refresh()
    with pytest.raises(NewsRefreshCooldownError):
        await service.refresh()
    await engine.dispose()


@pytest.mark.asyncio
async def test_refresh_continues_when_one_source_fails():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    repository = SQLAlchemyNewsRepository("sqlite+aiosqlite:///:memory:", engine=engine)
    await repository.initialize()
    sources = [
        NewsSource(source_id="bad_source", name="Bad", feed_url="https://bad.example/rss"),
        NewsSource(source_id="good_source", name="Good", feed_url="https://good.example/rss"),
    ]
    service = NewsIntelligenceService(repository, FakeFeedClient(), sources, refresh_cooldown_seconds=0)
    result = await service.refresh()
    assert result.failed_source_count == 1
    assert result.inserted_count == 1
    await engine.dispose()
