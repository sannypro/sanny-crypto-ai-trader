"""Load stored candle events and produce analysis responses."""

import time
from typing import Protocol

from sanny_crypto.analysis.engine import TechnicalIndicatorEngine
from sanny_crypto.analysis.levels import find_support_resistance
from sanny_crypto.analysis.models import (
    AnalysisCandle,
    MarketContext,
    TechnicalAnalysisResponse,
)
from sanny_crypto.exchange.bitbank.models import CandleInterval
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


class TechnicalAnalysisService:
    """Analyzes the newest stored candle revision for each timestamp."""

    def __init__(
        self,
        repository: CandleEventRepository,
        *,
        engine: TechnicalIndicatorEngine | None = None,
    ) -> None:
        self.repository = repository
        self.engine = engine or TechnicalIndicatorEngine()

    async def analyze(
        self,
        pair: str,
        interval: CandleInterval,
        *,
        limit: int = 200,
    ) -> TechnicalAnalysisResponse:
        if not 50 <= limit <= 1000:
            raise ValueError("Analysis lookback must be between 50 and 1000 candles.")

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

        candles = [item[1] for item in sorted(revisions.values(), key=lambda item: item[2].timestamp)]
        candles = candles[-limit:]
        if not candles:
            raise LookupError(f"No stored {interval} candles are available for {normalized_pair}.")

        points = self.engine.calculate(candles)
        latest = points[-1]
        supports, resistances = find_support_resistance(candles)

        if latest.ema_21 is None:
            price_vs_ema = "unavailable"
        else:
            price_vs_ema = "above" if latest.close > latest.ema_21 else "below"

        if latest.rsi_14 is None:
            rsi_state = "unavailable"
        elif latest.rsi_14 < 30:
            rsi_state = "oversold"
        elif latest.rsi_14 > 70:
            rsi_state = "overbought"
        else:
            rsi_state = "neutral"

        if (
            latest.bollinger_upper is None
            or latest.bollinger_lower is None
        ):
            band_position = "unavailable"
        elif latest.close > latest.bollinger_upper:
            band_position = "above_upper"
        elif latest.close < latest.bollinger_lower:
            band_position = "below_lower"
        else:
            band_position = "within_bands"

        return TechnicalAnalysisResponse(
            pair=normalized_pair,
            interval=interval,
            candle_count=len(candles),
            generated_at_ms=int(time.time() * 1000),
            latest=latest,
            series=points,
            support_levels=supports,
            resistance_levels=resistances,
            context=MarketContext(
                price_vs_ema_21=price_vs_ema,
                rsi_state=rsi_state,
                bollinger_position=band_position,
            ),
        )
