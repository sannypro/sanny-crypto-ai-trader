import pytest

from sanny_crypto.market_data.models import NormalizedMarketEvent
from sanny_crypto.news.models import NewsArticle
from sanny_crypto.strategy.service import StrategyResearchService


class MarketRepo:
    async def list_events(self, *, limit=100, pair=None, event_type=None):
        return []


class NewsRepo:
    def __init__(self, rows):
        self.rows = rows

    async def list_recent(self, *, limit=50, asset=None, impact=None):
        return self.rows[:limit]


def make_article(now):
    return NewsArticle(
        article_id="a" * 64, duplicate_group_id="b" * 64,
        source_id="source", source_name="Source", title="Bitcoin exploit incident",
        summary="", url="https://example.com/incident",
        published_at_ms=now - 60_000, first_seen_at_ms=now - 30_000,
        fetched_at_ms=now - 30_000, event_category="security_incident",
        impact="high", sentiment="negative", asset_symbols=["BTC"], freshness="fresh",
    )


@pytest.mark.asyncio
async def test_news_guard_fails_closed_when_no_news_articles_exist():
    service = StrategyResearchService(MarketRepo(), NewsRepo([]))
    result = await service.research("btc_jpy", now_ms=1_800_000_000_000)
    assert result.news_guard.state == "unavailable"
    assert result.trade_execution_enabled is False


@pytest.mark.asyncio
async def test_news_guard_flags_recent_high_impact_story():
    now = 1_800_000_000_000
    service = StrategyResearchService(MarketRepo(), NewsRepo([make_article(now)]))
    result = await service.research("btc_jpy", now_ms=now)
    assert result.news_guard.state == "high_impact_event"
    assert result.news_guard.high_impact_articles == 1
