"""Read stored candle history and produce market-intelligence results."""

import time
from typing import Protocol

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.exchange.bitbank.models import CandleInterval
from sanny_crypto.intelligence.engine import MarketIntelligenceEngine
from sanny_crypto.intelligence.models import MarketIntelligenceResponse
from sanny_crypto.market_data.models import NormalizedMarketEvent


class CandleEventRepository(Protocol):
    async def list_candle_events(
        self, *, pair: str, interval: str | None = None, limit: int = 12_000,
        statement_timeout_ms: int | None = None,
    ) -> list[NormalizedMarketEvent]: ...
    async def list_events(
        self, *, limit: int = 100, pair: str | None = None,
        event_type: str | None = None,
    ) -> list[NormalizedMarketEvent]: ...


class MarketIntelligenceService:
    """Analyze the newest stored candle revision for each candle timestamp."""

    def __init__(
        self,
        repository: CandleEventRepository,
        *,
        engine: MarketIntelligenceEngine | None = None,
    ) -> None:
        self.repository = repository
        self.engine = engine or MarketIntelligenceEngine()

    async def analyze(
        self,
        pair: str,
        interval: CandleInterval,
        *,
        limit: int = 200,
    ) -> MarketIntelligenceResponse:
        if not 50 <= limit <= 1000:
            raise ValueError("Intelligence lookback must be between 50 and 1000 candles.")

        normalized_pair = pair.strip().lower()
        candle_reader = getattr(self.repository, "list_candle_events", None)
        if callable(candle_reader):
            events = await candle_reader(
                pair=normalized_pair, interval=interval, limit=1000,
            )
        else:
            # Compatibility for lightweight/legacy repositories used by integrations.
            events = await self.repository.list_events(
                limit=1000, pair=normalized_pair, event_type="candle",
            )
        revisions: dict[int, tuple[int, str, AnalysisCandle]] = {}
        for event in events:
            payload = event.payload
            if payload.get("interval") != interval:
                continue
            try:
                candle = AnalysisCandle.model_validate(payload)
            except Exception:
                continue
            if candle.is_closed is False:
                continue
            if candle.is_closed is None:
                interval_ms = {"1min": 60_000, "5min": 300_000, "15min": 900_000}.get(interval)
                if event.source != "rest_historical" or interval_ms is None:
                    continue
                if candle.timestamp + interval_ms > int(time.time() * 1000):
                    continue
                candle = candle.model_copy(update={"is_closed": True})
            if candle.pair != normalized_pair:
                continue
            current = revisions.get(candle.timestamp)
            revision_key = (event.received_at_ms, event.event_id)
            if current is None or revision_key > (current[0], current[1]):
                revisions[candle.timestamp] = (event.received_at_ms, event.event_id, candle)

        candles = [
            item[2]
            for item in sorted(revisions.values(), key=lambda item: item[2].timestamp)
        ][-limit:]
        if not candles:
            raise LookupError(
                f"No stored {interval} candles are available for {normalized_pair}."
            )

        response = self.engine.analyze(candles)
        return response.model_copy(
            update={"generated_at_ms": int(time.time() * 1000)}
        )
