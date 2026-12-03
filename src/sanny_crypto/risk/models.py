"""Validated portfolio snapshots and risk-evaluation outputs."""
import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

RiskDecision = Literal["paper_approved", "rejected", "insufficient_data"]


class PaperPosition(BaseModel):
    pair: str
    quantity: Decimal = Field(gt=0)
    average_entry_price: Decimal = Field(gt=0)
    current_mark_price: Decimal = Field(gt=0)
    stop_loss_price: Decimal | None = None

    @field_validator("pair")
    @classmethod
    def validate_pair(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9]{2,20}_[a-z0-9]{2,20}", normalized):
            raise ValueError("Pair must use Bitbank pair format, for example btc_jpy.")
        return normalized


class PaperPortfolioSnapshot(BaseModel):
    equity_jpy: Decimal = Field(gt=0)
    available_cash_jpy: Decimal = Field(ge=0)
    realized_pnl_today_jpy: Decimal
    unrealized_pnl_today_jpy: Decimal = Decimal("0")
    open_positions: list[PaperPosition] = Field(default_factory=list, max_length=100)
    trades_today: int = Field(default=0, ge=0, le=10000)
    consecutive_losses: int = Field(default=0, ge=0, le=1000)
    last_loss_at_ms: int | None = Field(default=None, ge=0)


class RiskCandidate(BaseModel):
    pair: str
    research_candidate_approved: bool
    entry_reference_price: Decimal = Field(gt=0)
    stop_reference_price: Decimal
    minimum_order_amount: Decimal = Field(default=Decimal("0"), ge=0)
    amount_step: Decimal = Field(default=Decimal("0.00000001"), gt=0)

    @field_validator("pair")
    @classmethod
    def validate_pair(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9]{2,20}_[a-z0-9]{2,20}", normalized):
            raise ValueError("Pair must use Bitbank pair format, for example btc_jpy.")
        return normalized


class RiskEvaluationRequest(BaseModel):
    portfolio: PaperPortfolioSnapshot
    candidate: RiskCandidate
    now_ms: int | None = Field(default=None, ge=0)


class RiskLimits(BaseModel):
    max_daily_loss_pct: Decimal
    risk_per_trade_pct: Decimal
    max_open_risk_pct: Decimal
    max_position_pct: Decimal
    max_total_exposure_pct: Decimal
    cash_reserve_pct: Decimal
    max_open_positions: int
    max_trades_per_day: int
    max_consecutive_losses: int
    loss_cooldown_minutes: int


class RiskEvaluationResponse(BaseModel):
    pair: str
    decision: RiskDecision
    reasons: list[str] = Field(default_factory=list)
    equity_jpy: Decimal
    available_cash_jpy: Decimal
    daily_loss_pct: Decimal
    existing_exposure_jpy: Decimal
    existing_open_risk_jpy: Decimal | None = None
    risk_budget_jpy: Decimal = Decimal("0")
    proposed_quantity: Decimal = Decimal("0")
    proposed_notional_jpy: Decimal = Decimal("0")
    proposed_risk_jpy: Decimal = Decimal("0")
    proposed_position_pct: Decimal = Decimal("0")
    remaining_cash_after_proposal_jpy: Decimal = Decimal("0")
    limits: RiskLimits
    paper_only: bool = True
    order_submitted: bool = False
    note: str = (
        "Paper risk approval only. It is not an order or a loss guarantee. Gap risk, "
        "slippage, partial fills and exchange outages can exceed the reference stop."
    )
