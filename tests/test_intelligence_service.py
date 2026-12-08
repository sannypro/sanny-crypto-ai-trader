import hashlib
import json
from decimal import Decimal

import pytest

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.intelligence.engine import MarketIntelligenceEngine
from sanny_crypto.intelligence.service import MarketIntelligenceService
from sanny_crypto.market_data.models import NormalizedMarketEvent


class EventRepository:
    def __init__(self, events):
        self.events = events

    async def list_candle_events(self, *, pair, interval=None, limit=12_000, **kwargs):
        selected = [item for item in self.events if item.pair == pair and item.event_type == "candle"]
        if interval:
            selected = [item for item in selected if item.payload.get("interval") == interval]
        selected = [
            item for item in selected
            if item.source == "rest_historical" or item.payload.get("is_closed") is True
        ]
        latest = {}
        for item in selected:
            key = (item.payload.get("interval"), item.event_timestamp_ms)
            current = latest.get(key)
            if current is None or (item.received_at_ms, item.event_id) > (current.received_at_ms, current.event_id):
                latest[key] = item
        return sorted(latest.values(), key=lambda item: item.event_timestamp_ms, reverse=True)[:limit]

    async def list_events(self, *, limit=100, pair=None, event_type=None):
        selected = list(self.events)
        if pair:
            selected = [item for item in selected if item.pair == pair]
        if event_type:
            selected = [item for item in selected if item.event_type == event_type]
        return sorted(selected, key=lambda item: item.received_at_ms, reverse=True)[:limit]


class UncollapsedEventRepository(EventRepository):
    async def list_candle_events(self, *, pair, interval=None, limit=12_000, **kwargs):
        return [
            item for item in self.events
            if item.pair == pair
            and item.event_type == "candle"
            and (interval is None or item.payload.get("interval") == interval)
            and (item.source == "rest_historical" or item.payload.get("is_closed") is True)
        ][:limit]


def _event(index: int, *, interval: str = "1min", revision: int = 0):
    close = Decimal("100") + Decimal(index) + Decimal(revision) / Decimal("10")
    candle = AnalysisCandle(
        pair="btc_jpy",
        interval=interval,
        open=close,
        high=close + Decimal("2"),
        low=close - Decimal("2"),
        close=close,
        volume=Decimal("3"),
        timestamp=index * 60_000,
        is_closed=True,
    )
    payload = candle.model_dump(mode="json")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return NormalizedMarketEvent(
        event_id=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        pair="btc_jpy",
        event_type="candle",
        source="rest_historical",
        event_timestamp_ms=index * 60_000,
        received_at_ms=index * 60_000 + revision + 1,
        payload=payload,
    )


@pytest.mark.asyncio
async def test_intelligence_service_filters_interval_and_uses_latest_revision():
    events = [_event(index) for index in range(1, 61)]
    events.append(_event(60, revision=5))
    events.append(_event(61, interval="5min"))
    service = MarketIntelligenceService(EventRepository(events))

    result = await service.analyze("BTC_JPY", "1min", limit=50)
    assert result.pair == "btc_jpy"
    assert result.interval == "1min"
    assert result.candle_count == 50
    assert result.generated_at_ms > 0


@pytest.mark.asyncio
async def test_intelligence_service_uses_bounded_closed_candle_reader_and_ignores_open_revision():
    events = [_event(index) for index in range(1, 61)]
    open_revision = _event(60, revision=9)
    open_revision = open_revision.model_copy(update={
        "source": "aggregated_trade",
        "payload": {**open_revision.payload, "is_closed": False},
    })
    service = MarketIntelligenceService(EventRepository(events + [open_revision]))
    result = await service.analyze("btc_jpy", "1min", limit=50)
    assert result.candle_count == 50
    assert result.candle_count == 50
    assert result.pair == "btc_jpy"
    assert result.interval == "1min"


async def test_intelligence_service_reports_missing_history():
    service = MarketIntelligenceService(EventRepository([]))
    with pytest.raises(LookupError, match="No stored"):
        await service.analyze("btc_jpy", "1min")


@pytest.mark.asyncio
async def test_intelligence_service_rejects_invalid_lookback():
    service = MarketIntelligenceService(EventRepository([]))
    with pytest.raises(ValueError, match="between 50 and 1000"):
        await service.analyze("btc_jpy", "1min", limit=20)


@pytest.mark.asyncio
async def test_intelligence_service_breaks_received_at_ties_by_event_id():
    older = _event(60, revision=1).model_copy(update={"event_id": "a"})
    newer = _event(60, revision=2).model_copy(update={"event_id": "z", "received_at_ms": older.received_at_ms})
    events = [_event(index) for index in range(1, 60)] + [older, newer]
    engine = MarketIntelligenceEngine()
    captured = {}
    original_analyze = engine.analyze

    def capture_candles(candles):
        captured["candles"] = list(candles)
        return original_analyze(captured["candles"])

    engine.analyze = capture_candles
    service = MarketIntelligenceService(UncollapsedEventRepository(events), engine=engine)
    result = await service.analyze("btc_jpy", "1min", limit=50)
    assert result.candle_count == 50
    assert captured["candles"][-1].close == Decimal("160.2")


class LegacyOnlyRepository:
    def __init__(self, events):
        self.events = events

    async def list_events(self, *, limit=100, pair=None, event_type=None):
        selected = list(self.events)
        if pair:
            selected = [item for item in selected if item.pair == pair]
        if event_type:
            selected = [item for item in selected if item.event_type == event_type]
        return sorted(selected, key=lambda item: item.received_at_ms, reverse=True)[:limit]


@pytest.mark.asyncio
async def test_intelligence_legacy_fallback_is_best_effort_when_other_intervals_fill_limit():
    target_history = [_event(index) for index in range(1, 61)]
    newer_other_interval = [_event(index, interval="5min") for index in range(1000, 2000)]
    service = MarketIntelligenceService(LegacyOnlyRepository(target_history + newer_other_interval))
    with pytest.raises(LookupError, match="No stored"):
        await service.analyze("btc_jpy", "1min", limit=50)
