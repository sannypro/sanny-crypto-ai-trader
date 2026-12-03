"""Walk-forward selection reports with explicit out-of-sample and stress evidence."""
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
    training_strategies_tested: int = 0
    training_selected_strategy: StrategyName | None = None
    training_return_pct: Decimal | None = None
    training_drawdown_pct: Decimal | None = None
    out_of_sample_return_pct: Decimal | None = None
    out_of_sample_drawdown_pct: Decimal | None = None
    out_of_sample_trades: int = 0
    out_of_sample_profit_factor: Decimal | None = None
    stress_return_pct: Decimal | None = None
    stress_drawdown_pct: Decimal | None = None
    state: FoldState
    reasons: list[str] = Field(default_factory=list)


class AssetStrategyCandidate(BaseModel):
    pair: str
    scanner_rank: int | None = Field(default=None, ge=1)
    state: Literal["passed", "rejected", "insufficient_data"]
    selected_strategy: StrategyName | None = None
    folds_evaluated: int
    folds_passed: int
    positive_out_of_sample_folds: int = 0
    strategy_consistency_pct: Decimal | None = None
    mean_out_of_sample_return_pct: Decimal | None = None
    compounded_out_of_sample_return_pct: Decimal | None = None
    worst_out_of_sample_drawdown_pct: Decimal | None = None
    worst_stress_drawdown_pct: Decimal | None = None
    worst_stress_return_pct: Decimal | None = None
    total_out_of_sample_trades: int = 0
    strategy_trials: int = 0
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
    minimum_training_candles_1m: int = 6000
    minimum_test_candles_1m: int = 720
    minimum_out_of_sample_folds: int = 5
    minimum_positive_out_of_sample_folds: int = 4
    minimum_strategy_consistency_pct: Decimal = Decimal("100")
    minimum_total_out_of_sample_trades: int = 25
    maximum_acceptable_drawdown_pct: Decimal = Decimal("3")
    maximum_stress_drawdown_pct: Decimal = Decimal("6")
    strategy_trials_evaluated: int = 0
    pbo_computed: bool = False
    deflated_sharpe_ratio_computed: bool = False
    historical_news_filter_applied: bool = False
    candidates: list[AssetStrategyCandidate]
    no_trade_recommendation: bool
    validation_policy: str = "expanding_walk_forward_v2"
    note: str = (
        "Selection uses closed candles, chronological expanding train/OOS folds, fixed strategy "
        "families and cost-aware stress checks. PBO and Deflated Sharpe are not computed. "
        "This report is not a forecast, a guaranteed profitable strategy, or permission for live orders."
    )
