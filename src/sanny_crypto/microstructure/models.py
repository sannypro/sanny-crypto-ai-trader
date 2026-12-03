"""Order-book metrics and execution-cost estimate contracts."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

MicrostructureState = Literal["ready", "rejected", "unavailable"]


class DepthBand(BaseModel):
    band_bps: int
    bid_depth_jpy: Decimal
    ask_depth_jpy: Decimal
    total_depth_jpy: Decimal
    imbalance: Decimal = Field(ge=-1, le=1)


class MicrostructureCandidate(BaseModel):
    pair: str
    state: MicrostructureState
    book_timestamp_ms: int | None = None
    book_age_seconds: Decimal | None = None
    sequence_id: str | None = None
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    mid_price: Decimal | None = None
    spread_bps: Decimal | None = None
    ticker_mid_dislocation_bps: Decimal | None = None
    depth_10_bps: DepthBand | None = None
    depth_25_bps: DepthBand | None = None
    depth_50_bps: DepthBand | None = None
    requested_notional_jpy: Decimal
    buy_filled_notional_jpy: Decimal = Decimal("0")
    sell_filled_notional_jpy: Decimal = Decimal("0")
    buy_fill_ratio_pct: Decimal = Decimal("0")
    sell_fill_ratio_pct: Decimal = Decimal("0")
    estimated_buy_slippage_bps: Decimal | None = None
    estimated_sell_slippage_bps: Decimal | None = None
    book_imbalance_25_bps: Decimal | None = Field(default=None, ge=-1, le=1)
    state_flags: list[str] = Field(default_factory=list)
    note: str = "Snapshot-derived estimate only; not a guaranteed fill or trading instruction."


class MicrostructureResponse(BaseModel):
    generated_at_ms: int
    requested_notional_jpy: Decimal
    universe_eligible_count: int
    snapshots_requested: int
    snapshots_received: int
    ready_count: int
    rejected_count: int
    unavailable_count: int
    maximum_book_age_seconds: int
    maximum_slippage_bps: Decimal
    maximum_ticker_dislocation_bps: Decimal
    candidates: list[MicrostructureCandidate]
    note: str = (
        "Order-book snapshots are point-in-time estimates. Actual execution may differ due to "
        "latency, cancellations, queue priority, partial fills and market movement."
    )
