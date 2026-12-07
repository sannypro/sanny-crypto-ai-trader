import asyncio
import hashlib
import time

import pytest

from sanny_crypto.backtest.engine import ShortTermBacktestEngine
from sanny_crypto.backtest.service import BacktestService
from sanny_crypto.market_data.models import NormalizedMarketEvent
from sanny_crypto.news.models import NewsArticle
from sanny_crypto.strategy.service import StrategyResearchService


class MarketRepo:
    async def list_events(self, *, limit=100, pair=None, event_type=None):
        return []


class NewsRepo:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def list_recent(self, *, limit=50, asset=None, impact=None):
        self.calls.append(limit)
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




@pytest.mark.asyncio
async def test_cpu_bound_strategy_evaluation_does_not_block_event_loop():
    class SlowStrategyEngine(CaptureStrategyEngine):
        def evaluate(self, pair, frames, **kwargs):
            time.sleep(0.08)
            return super().evaluate(pair, frames, **kwargs)

    now = 1_800_000_000_000
    market = MarketRepo()
    engine = SlowStrategyEngine()
    service = StrategyResearchService(market, NewsRepo([]), engine=engine)
    marker = asyncio.Event()

    async def event_loop_marker():
        await asyncio.sleep(0.01)
        marker.set()

    marker_task = asyncio.create_task(event_loop_marker())
    await service.research("btc_jpy", now_ms=now)
    assert marker.is_set()
    await marker_task



class IntervalMarketRepo:
    def __init__(self, rows_by_interval):
        self.rows_by_interval = rows_by_interval
        self.calls = []

    async def list_events(self, *, limit=100, pair=None, event_type=None):
        raise AssertionError("mixed-timeframe query must not be used when candle reader exists")

    async def list_candle_events(
        self, *, pair, interval=None, limit=12000, statement_timeout_ms=None,
        start_timestamp_ms=None, end_timestamp_ms=None,
    ):
        self.calls.append((pair, interval, limit))
        rows = [
            event for event in self.rows_by_interval[interval]
            if (start_timestamp_ms is None or event.event_timestamp_ms >= start_timestamp_ms)
            and (end_timestamp_ms is None or event.event_timestamp_ms < end_timestamp_ms)
        ]
        return sorted(
            rows,
            key=lambda event: event.event_timestamp_ms,
            reverse=True,
        )[:limit]


class CaptureStrategyEngine:
    def __init__(self):
        self.frames = None
        self.kwargs = None

    def evaluate(self, pair, frames, **kwargs):
        self.frames = frames
        self.kwargs = kwargs
        return frames


def make_candle_events(pair, interval, *, now_ms, count=60):
    duration = {"1min": 60_000, "5min": 300_000, "15min": 900_000}[interval]
    latest_open = (now_ms // duration) * duration - duration
    first_open = latest_open - (count - 1) * duration
    rows = []
    for index in range(count):
        timestamp = first_open + index * duration
        payload = {
            "pair": pair,
            "interval": interval,
            "open": "100",
            "high": "102",
            "low": "99",
            "close": str(100 + index / 100),
            "volume": "10",
            "timestamp": timestamp,
            "is_closed": True,
        }
        event_id = hashlib.sha256(
            f"{pair}:{interval}:{timestamp}".encode("utf-8")
        ).hexdigest()
        rows.append(NormalizedMarketEvent(
            event_id=event_id,
            exchange="bitbank",
            pair=pair,
            event_type="candle",
            source="rest_historical",
            event_timestamp_ms=timestamp,
            received_at_ms=now_ms + index,
            payload=payload,
        ))
    return rows


@pytest.mark.asyncio
async def test_strategy_research_loads_each_timeframe_with_its_own_limit():
    now = 1_800_000_000_000
    rows = {
        interval: make_candle_events("btc_jpy", interval, now_ms=now)
        for interval in ("1min", "5min", "15min")
    }
    market = IntervalMarketRepo(rows)
    engine = CaptureStrategyEngine()
    service = StrategyResearchService(market, NewsRepo([]), engine=engine)

    result = await service.research("btc_jpy", limit=60, now_ms=now)

    assert set(result) == {"1min", "5min", "15min"}
    assert all(len(result[interval]) == 60 for interval in result)
    assert market.calls == [
        ("btc_jpy", "1min", 60),
        ("btc_jpy", "5min", 60),
        ("btc_jpy", "15min", 60),
    ]


@pytest.mark.asyncio
async def test_strategy_research_reuses_backtest_frames_without_market_reads():
    now = 1_800_000_000_000
    rows = {
        interval: make_candle_events("btc_jpy", interval, now_ms=now, count=300)
        for interval in ("1min", "5min", "15min")
    }
    snapshot_repository = IntervalMarketRepo(rows)
    preloaded = await BacktestService(
        snapshot_repository, ShortTermBacktestEngine()
    ).load_frames("btc_jpy", limit=250, now_ms=now)

    shared_repository = IntervalMarketRepo(rows)
    shared_engine = CaptureStrategyEngine()
    shared_service = StrategyResearchService(
        shared_repository, NewsRepo([]), engine=shared_engine
    )
    shared_result = await shared_service.research(
        "btc_jpy",
        limit=250,
        now_ms=now,
        preloaded_frames=preloaded,
    )

    baseline_repository = IntervalMarketRepo(rows)
    baseline_engine = CaptureStrategyEngine()
    baseline_service = StrategyResearchService(
        baseline_repository, NewsRepo([]), engine=baseline_engine
    )
    baseline_result = await baseline_service.research(
        "btc_jpy", limit=250, now_ms=now,
    )

    assert set(shared_result) == {"1min", "5min", "15min"}
    assert all(len(shared_result[interval]) == 250 for interval in shared_result)
    assert shared_repository.calls == []
    assert snapshot_repository.calls == [
        ("btc_jpy", "1min", 250),
        ("btc_jpy", "5min", 250),
        ("btc_jpy", "15min", 250),
    ]
    assert baseline_repository.calls == [
        ("btc_jpy", "1min", 250),
        ("btc_jpy", "5min", 250),
        ("btc_jpy", "15min", 250),
    ]
    assert shared_engine.frames == baseline_engine.frames
    assert shared_result == baseline_result

@pytest.mark.asyncio
async def test_strategy_research_uses_preloaded_news_for_news_guard_without_db_read():
    now = 1_800_000_000_000
    news = NewsRepo([make_article(now)])
    engine = CaptureStrategyEngine()
    service = StrategyResearchService(MarketRepo(), news, engine=engine)

    await service.research(
        "btc_jpy",
        now_ms=now,
        preloaded_frames={"1min": [], "5min": [], "15min": []},
        preloaded_articles=news.rows,
    )

    assert news.calls == []
    assert engine.kwargs["news_guard"].state == "high_impact_event"
    assert engine.kwargs["news_guard"].high_impact_articles == 1
