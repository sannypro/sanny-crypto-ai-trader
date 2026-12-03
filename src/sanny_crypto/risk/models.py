"""Risk-evaluation request and response contracts."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field


class PaperPortfolioSnapshot(BaseModel):
    """A snapshot supplied by the paper ledger; daily P&L includes unrealized P&L."""

    equity_jpy: Decimal = Field(gt=0)
    available_cash_jpy: Decimal = Field(ge=0)
    current_open_exposure_jpy: Decimal = Field(ge=0)
    active_positions_count: int = Field(default=0, ge=0)
    day_start_equity_jpy: Decimal = Field(gt=0)
    daily_pnl_jpy: Decimal
    trades_today: int = Field(default=0, ge=0)
    consecutive_losses: int = Field(default=0, ge=0)
    last_loss_at_ms: int | None = Field(default=None, ge=0)
    open_position_pairs: list[str] = Field(default_factory=list)


class RiskEvaluationRequest(BaseModel):
    pair: str = Field(min_length=4, max_length=41)
    entry_price: Decimal = Field(gt=0)
    stop_price: Decimal = Field(gt=0)
    target_price: Decimal | None = Field(default=None, gt=0)
    portfolio: PaperPortfolioSnapshot
    strategy_candidate_approved: bool = False
    market_data_fresh: bool = False
    news_guard_clear: bool = False
    order_book_state: Literal["ready", "rejected", "unavailable"] = "unavailable"
    estimated_slippage_bps_per_side: Decimal = Field(default=Decimal("5"), ge=0, le=1000)
    spread_cost_buffer_bps: Decimal = Field(default=Decimal("10"), ge=0, le=1000)


class RiskEvaluationResponse(BaseModel):
    pair: str
    state: Literal["approved", "blocked"]
    side: Literal["long_spot_only"] = "long_spot_only"
    evaluation_timestamp_ms: int
    kill_switch_enabled: bool
    pair_exchange_status: str | None
    taker_fee_bps_per_side: Decimal
    estimated_round_trip_cost_bps: Decimal
    risk_budget_jpy: Decimal
    daily_loss_remaining_jpy: Decimal
    maximum_position_notional_jpy: Decimal
    approved_quantity: Decimal
    approved_notional_jpy: Decimal
    estimated_stop_loss_including_costs_jpy: Decimal
    estimated_total_cost_jpy: Decimal
    estimated_risk_pct_of_equity: Decimal
    gross_reward_risk_ratio: Decimal | None = None
    rejection_reasons: list[str] = Field(default_factory=list)
    note: str = (
        "This is a paper-risk calculation only. It does not reserve balances, place orders, "
        "guarantee stop execution, or protect against gaps and slippage beyond assumptions."
    )


class RiskControlsResponse(BaseModel):
    trading_mode: str
    live_trading_enabled: bool
    kill_switch_enabled: bool
    risk_per_trade_pct: Decimal
    maximum_daily_loss_pct: Decimal
    maximum_position_pct: Decimal
    maximum_portfolio_exposure_pct: Decimal
    maximum_open_positions: int
    maximum_trades_per_day: int
    maximum_consecutive_losses: int
    loss_cooldown_seconds: int
    minimum_order_notional_jpy: Decimal
    minimum_reward_risk_ratio: Decimal
    note: str = "Configured safety limits are guardrails, not a guarantee against losses."
