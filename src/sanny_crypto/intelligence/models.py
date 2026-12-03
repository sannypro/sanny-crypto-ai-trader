"""Contracts for descriptive market-intelligence outputs."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from sanny_crypto.exchange.bitbank.models import CandleInterval


MarketRegime = Literal["bullish", "bearish", "sideways", "transitional", "unknown"]
VolatilityRegime = Literal["low", "normal", "high", "unknown"]
MomentumLabel = Literal["strong_bullish", "bullish", "neutral", "bearish", "strong_bearish", "unknown"]
BreakoutStatus = Literal[
    "none",
    "bullish_candidate",
    "bearish_candidate",
    "bullish_confirmed",
    "bearish_confirmed",
]


class BreakoutAnalysis(BaseModel):
    status: BreakoutStatus
    reference_high: Decimal | None = None
    reference_low: Decimal | None = None
    volume_ratio: Decimal | None = None
    adx_threshold_met: bool | None = None
    candle_closed: bool | None = None
    confirmation_reasons: list[str] = Field(default_factory=list)


class MarketIntelligenceResponse(BaseModel):
    pair: str
    interval: CandleInterval
    candle_count: int
    generated_at_ms: int
    market_regime: MarketRegime
    regime_confidence: Decimal | None = Field(default=None, ge=0, le=100)
    adx_14: Decimal | None = None
    plus_di_14: Decimal | None = None
    minus_di_14: Decimal | None = None
    volatility_regime: VolatilityRegime
    atr_percent: Decimal | None = None
    atr_baseline_percent: Decimal | None = None
    momentum_score: Decimal | None = Field(default=None, ge=-100, le=100)
    momentum_label: MomentumLabel
    volume_ratio: Decimal | None = None
    volume_anomaly: bool | None = None
    breakout: BreakoutAnalysis
    condition_score: int | None = Field(default=None, ge=0, le=100)
    factors: list[str] = Field(default_factory=list)
    note: str = (
        "Descriptive market analytics only. Scores are heuristic, are not trade probabilities, "
        "and must not be treated as buy/sell instructions."
    )
