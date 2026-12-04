"""Transparent short-horizon strategy research contracts."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

StrategyName = Literal["trend_pullback", "confirmed_breakout", "mean_reversion", "dip_buying"]
STRATEGY_LIBRARY: tuple[StrategyName, ...] = (
    "trend_pullback",
    "confirmed_breakout",
    "mean_reversion",
    "dip_buying",
)
StrategyState = Literal["research_candidate", "rejected", "insufficient_data"]
NewsGuardState = Literal["clear", "high_impact_event", "unavailable", "stale"]


class NewsGuardSummary(BaseModel):
    state: NewsGuardState
    checked_articles: int
    high_impact_articles: int
    flags: list[str] = Field(default_factory=list)


class TimeframeSummary(BaseModel):
    interval: Literal["1min", "5min", "15min"]
    candle_count: int
    latest_closed_candle_timestamp_ms: int | None = None
    market_regime: str = "unknown"
    volatility_regime: str = "unknown"
    adx_14: Decimal | None = None
    momentum_label: str = "unknown"
    volume_ratio: Decimal | None = None
    breakout_status: str = "none"
    ema_9: Decimal | None = None
    ema_21: Decimal | None = None
    rsi_14: Decimal | None = None
    macd_histogram: Decimal | None = None
    atr_14: Decimal | None = None


class StrategyCandidate(BaseModel):
    strategy: StrategyName
    state: StrategyState
    side: Literal["long_spot_only"] = "long_spot_only"
    entry_reference_price: Decimal | None = None
    stop_reference_price: Decimal | None = None
    target_reference_price: Decimal | None = None
    stop_risk_bps: Decimal | None = None
    gross_target_move_bps: Decimal | None = None
    assumed_taker_fee_bps_per_side: Decimal
    estimated_slippage_buffer_bps_per_side: Decimal
    spread_cost_buffer_bps: Decimal
    estimated_round_trip_cost_bps: Decimal
    net_target_headroom_bps: Decimal | None = None
    gross_reward_risk_ratio: Decimal | None = None
    rejection_reasons: list[str] = Field(default_factory=list)
    missing_execution_checks: list[str] = Field(default_factory=list)
    explanation: str


class StrategyResearchResponse(BaseModel):
    pair: str
    generated_at_ms: int
    timeframes: list[TimeframeSummary]
    news_guard: NewsGuardSummary
    fee_source: Literal["bitbank_pair_metadata", "configured_assumption"]
    candidates: list[StrategyCandidate]
    trade_execution_enabled: bool = False
    note: str = (
        "Research candidates are not buy/sell instructions, forecasts, or calibrated win probabilities. "
        "No order can be submitted from this endpoint."
    )
