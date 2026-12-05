"""Persistent paper-account, position, order, fill and cash-ledger contracts."""

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from sanny_crypto.risk.models import RiskEvaluationResponse
from sanny_crypto.strategy.models import StrategyName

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
    stop_price_jpy: Decimal | None = None
    target_price_jpy: Decimal | None = None
    trailing_stop_bps: Decimal = Decimal("0")
    high_watermark_price_jpy: Decimal | None = None
    target_triggered: bool = False
    controls_active: bool = False
    unit_amount: Decimal = Decimal("0")
    minimum_amount: Decimal = Decimal("0")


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


class PaperManageAction(BaseModel):
    pair: str
    state: Literal["holding", "partial_exit", "closed", "blocked"]
    reason: str
    mark_price_jpy: Decimal | None = None
    effective_stop_price_jpy: Decimal | None = None
    exit_quantity: Decimal = Decimal("0")
    remaining_quantity: Decimal = Decimal("0")
    order: PaperOrderResponse | None = None
    execution: PaperExecutionResult | None = None
    rejection_reasons: list[str] = Field(default_factory=list)


class PaperManageResponse(BaseModel):
    generated_at_ms: int
    checked_positions: int
    holding_count: int
    exited_count: int
    blocked_count: int
    actions: list[PaperManageAction]
    note: str = (
        "Paper-only position management using public ticker and order-book snapshots. "
        "Exits are simulated and not guaranteed exchange fills."
    )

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





class PaperAutoEntryCycleResponse(BaseModel):
    state: Literal["disabled", "no_eligible_candidates", "no_trade", "blocked", "filled", "already_processed"]
    generated_at_ms: int
    decision_audit_id: str | None = None
    scanner_eligible_pairs: int = 0
    pairs_evaluated: int = 0
    selected_pair: str | None = None
    selected_strategy: StrategyName | None = None
    selection_status: str | None = None
    analysis_order: Literal["gemini_then_python"] | None = None
    gemini_assessments: list[dict[str, Any]] = Field(default_factory=list)
    python_validations: list[dict[str, Any]] = Field(default_factory=list)
    shadow_candidates: list[dict[str, Any]] = Field(default_factory=list)
    paper_execution: PaperExecutionOutcome | None = None
    rejection_reasons: list[str] = Field(default_factory=list)
    note: str = (
        "Gemini is the primary analyst; Python independently validates multi-timeframe "
        "strategy rules, then walk-forward, news, microstructure and portfolio-risk gates apply. "
        "No exchange order is submitted."
    )


class PaperStrategyOpenPosition(BaseModel):
    pair: str
    open_lot_count: int
    quantity: Decimal
    cost_basis_jpy: Decimal
    marked_position_value_jpy: Decimal | None = None
    unrealized_pnl_jpy: Decimal | None = None


class PaperStrategyAttribution(BaseModel):
    strategy: str
    realized_exit_count: int
    winning_exits: int
    losing_exits: int
    breakeven_exits: int
    win_rate_pct: Decimal
    net_realized_pnl_jpy: Decimal
    gross_profit_jpy: Decimal
    gross_loss_jpy: Decimal
    profit_factor: Decimal | None = None
    open_positions: list[PaperStrategyOpenPosition] = Field(default_factory=list)


class PaperPerformanceReport(BaseModel):
    generated_at_ms: int
    currency: str = "JPY"
    environment: Literal["paper"] = "paper"
    initial_cash_jpy: Decimal
    cash_balance_jpy: Decimal
    marked_position_value_jpy: Decimal
    unrealized_pnl_jpy: Decimal
    realized_pnl_jpy: Decimal
    total_pnl_jpy: Decimal
    equity_jpy: Decimal
    total_return_pct: Decimal
    daily_pnl_jpy: Decimal
    daily_return_pct: Decimal
    total_orders: int
    buy_orders: int
    sell_orders: int
    total_fills: int
    realized_exit_count: int
    winning_exits: int
    losing_exits: int
    breakeven_exits: int
    win_rate_pct: Decimal
    gross_profit_jpy: Decimal
    gross_loss_jpy: Decimal
    profit_factor: Decimal | None = None
    average_winning_exit_jpy: Decimal
    average_losing_exit_jpy: Decimal
    total_fees_jpy: Decimal
    buy_turnover_jpy: Decimal
    sell_turnover_jpy: Decimal
    open_positions: int
    active_positions: list[str]
    strategy_attribution: list[PaperStrategyAttribution] = Field(default_factory=list)
    unattributed_realized_exit_count: int = 0
    unattributed_realized_pnl_jpy: Decimal = Decimal("0")
    unattributed_open_positions: list[PaperStrategyOpenPosition] = Field(default_factory=list)
    note: str = (
        "Metrics come from the paper ledger. Unrealized P&L uses fresh ticker marks. "
        "Exit statistics count SELL fills including partial exits, not completed round trips. "
        "Strategy attribution follows FIFO entry lots; legacy lots without reliable strategy metadata "
        "remain unattributed. Strategy results are paper-only and do not imply future performance."
    )

class PaperSchedulerStatus(BaseModel):
    enabled: bool
    running: bool
    interval_seconds: int
    lease_seconds: int
    auto_entry_enabled: bool = False
    auto_entry_interval_seconds: int | None = None
    last_auto_entry_started_at_ms: int | None = None
    last_auto_entry_completed_at_ms: int | None = None
    last_auto_entry_success_at_ms: int | None = None
    last_auto_entry_state: str | None = None
    last_auto_entry_error: str | None = None
    last_auto_entry_result: PaperAutoEntryCycleResponse | None = None
    last_started_at_ms: int | None = None
    last_completed_at_ms: int | None = None
    last_success_at_ms: int | None = None
    runs_completed: int = 0
    runs_skipped_lease: int = 0
    last_error: str | None = None
    last_result: PaperManageResponse | None = None
    shared_lease_owner: str | None = None
    shared_lease_until_ms: int | None = None
