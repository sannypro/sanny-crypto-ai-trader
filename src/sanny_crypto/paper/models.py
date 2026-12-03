"""Persistent paper-account, position, order, fill and cash-ledger contracts."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

PaperSide = Literal["buy", "sell"]
PaperOrderStatus = Literal["filled"]
PaperLedgerEntryType = Literal["initial_deposit", "buy_fill", "sell_fill"]


class PaperAccountResponse(BaseModel):
    account_id: str
    environment: Literal["paper"] = "paper"
    quote_currency: str
    initial_cash_jpy: Decimal
    cash_balance_jpy: Decimal
    created_at_ms: int
    updated_at_ms: int


class PaperPositionResponse(BaseModel):
    pair: str
    quantity: Decimal
    average_entry_price: Decimal
    cost_basis_jpy: Decimal
    realized_pnl_jpy: Decimal
    opened_at_ms: int
    updated_at_ms: int


class PaperOrderResponse(BaseModel):
    order_id: str
    account_id: str
    idempotency_key: str
    pair: str
    side: PaperSide
    order_type: Literal["market"] = "market"
    requested_quantity: Decimal
    filled_quantity: Decimal
    average_fill_price: Decimal
    fee_paid_jpy: Decimal
    status: PaperOrderStatus
    created_at_ms: int
    updated_at_ms: int
    metadata: dict = Field(default_factory=dict)


class PaperFillResponse(BaseModel):
    fill_id: str
    order_id: str
    account_id: str
    pair: str
    side: PaperSide
    quantity: Decimal
    price: Decimal
    notional_jpy: Decimal
    fee_jpy: Decimal
    timestamp_ms: int


class PaperLedgerEntryResponse(BaseModel):
    entry_id: str
    account_id: str
    order_id: str | None = None
    fill_id: str | None = None
    entry_type: PaperLedgerEntryType
    amount_jpy: Decimal
    balance_after_jpy: Decimal
    timestamp_ms: int
    metadata: dict = Field(default_factory=dict)


class PaperPortfolioResponse(BaseModel):
    account: PaperAccountResponse
    open_positions: list[PaperPositionResponse]
    recent_orders: list[PaperOrderResponse]
    recent_fills: list[PaperFillResponse]
    recent_ledger_entries: list[PaperLedgerEntryResponse]
    note: str = (
        "Paper-only cash and fill ledger. Position market value is not marked to market. "
        "No exchange order is submitted and this snapshot is not a profit forecast."
    )


class PaperExecutionLevelFill(BaseModel):
    price: Decimal
    quantity: Decimal
    notional_jpy: Decimal


class PaperExecutionResult(BaseModel):
    pair: str
    side: PaperSide
    state: Literal["simulated_full_fill"] = "simulated_full_fill"
    quantity: Decimal
    average_fill_price: Decimal
    notional_jpy: Decimal
    fee_bps_per_side: Decimal
    estimated_fee_jpy: Decimal
    top_of_book_price: Decimal
    slippage_bps: Decimal
    book_timestamp_ms: int
    book_age_seconds: Decimal
    simulated_at_ms: int
    levels_consumed: list[PaperExecutionLevelFill]
    note: str = (
        "Deterministic paper fill estimate from one public order-book snapshot. "
        "No order was submitted; latency, queue priority, cancellations and market movement are not modeled."
    )

from sanny_crypto.risk.models import RiskEvaluationResponse
from sanny_crypto.strategy.models import StrategyName


class PaperEntryRequest(BaseModel):
    pair: str = Field(min_length=4, max_length=41)
    strategy: StrategyName = "trend_pullback"
    idempotency_key: str = Field(min_length=8, max_length=128)


class PaperExecutionOutcome(BaseModel):
    state: Literal["filled", "blocked", "already_processed"]
    pair: str
    strategy: StrategyName
    generated_at_ms: int
    order: PaperOrderResponse | None = None
    execution: PaperExecutionResult | None = None
    risk_evaluation: RiskEvaluationResponse | None = None
    rejection_reasons: list[str] = Field(default_factory=list)
    note: str = (
        "Paper-only strategy entry. This endpoint uses public market data and a simulated fill; "
        "it never submits, signs or cancels an exchange order. A snapshot simulation is not a guaranteed fill."
    )
)
