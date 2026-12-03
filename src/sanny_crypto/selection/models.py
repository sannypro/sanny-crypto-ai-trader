"""Walk-forward selection reports with explicit out-of-sample results."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from sanny_crypto.strategy.models import StrategyName

FoldState = Literal["passed", "failed", "no_training_candidate", "insufficient_data"]
SelectionState = Literal["selected", "no_strategy_passed", "insufficient_data"]


class WalkForwardFold(BaseModel):
    fold_index: int
    training_start_ms: int
    training_end_ms: int
    out_of_sample_start_ms: int
    out_of_sample_end_ms: int
    training_selected_strategy: StrategyName | None = None
    training_return_pct: Decimal | None = None
    training_drawdown_pct: Decimal | None = None
    out_of_sample_return_pct: Decimal | None = None
    out_of_sample_drawdown_pct: Decimal | None = None
    out_of_sample_trades: int = 0
    out_of_sample_profit_factor: Decimal | None = None
    state: FoldState
    reasons: list[str] = Field(default_factory=list)


class AssetStrategyCandidate(BaseModel):
    pair: str
    state: Literal["passed", "rejected", "insufficient_data"]
    selected_strategy: StrategyName | None = None
    folds_evaluated: int
    folds_passed: int
    mean_out_of_sample_return_pct: Decimal | None = None
    compounded_out_of_sample_return_pct: Decimal | None = None
    worst_out_of_sample_drawdown_pct: Decimal | None = None
    total_out_of_sample_trades: int = 0
    selection_score: Decimal | None = None
    reasons: list[str] = Field(default_factory=list)
    folds: list[WalkForwardFold] = Field(default_factory=list)


class WalkForwardSelectionResponse(BaseModel):
    generated_at_ms: int
    status: SelectionState
    selected_pair: str | None = None
    selected_strategy: StrategyName | None = None
    total_scanner_eligible_pairs: int
    pairs_evaluated: int
    minimum_out_of_sample_folds: int
    maximum_acceptable_drawdown_pct: Decimal
    candidates: list[AssetStrategyCandidate]
    no_trade_recommendation: bool
    note: str = (
        "Selection is based on historical walk-forward evidence only. It is not a prediction, "
        "a guaranteed profitable strategy, or permission to submit a live order."
    )
