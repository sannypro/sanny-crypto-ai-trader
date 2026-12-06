"""Walk-forward selection reports with explicit out-of-sample and stress evidence."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from sanny_crypto.strategy.models import StrategyName
from sanny_crypto.scanner.models import MarketCandidate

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



ReadinessCode = Literal["READY", "PENDING_DATA", "STALE_DATA", "DATA_GAP"]


class SelectionDataReadinessResponse(BaseModel):
    pair: str
    generated_at_ms: int
    status: Literal["ready", "insufficient_data", "gapped_data", "stale_data"]
    readiness_code: ReadinessCode = "PENDING_DATA"
    eligible_for_walk_forward: bool
    minimum_required_1m_candles: int = 9600
    minimum_required_5m_candles: int = 1920
    minimum_required_15m_candles: int = 640
    observed_1m_candles: int
    observed_5m_candles: int
    observed_15m_candles: int
    latest_1m_close_timestamp_ms: int | None = None
    latest_1m_age_seconds: Decimal | None = None
    latest_5m_close_timestamp_ms: int | None = None
    latest_5m_age_seconds: Decimal | None = None
    latest_15m_close_timestamp_ms: int | None = None
    latest_15m_age_seconds: Decimal | None = None
    maximum_allowed_latest_age_seconds: int = 300
    one_minute_gap_count: int = 0
    five_minute_gap_count: int = 0
    fifteen_minute_gap_count: int = 0
    first_1m_timestamp_ms: int | None = None
    last_1m_timestamp_ms: int | None = None
    common_coverage_minutes: int | None = None
    minimum_common_coverage_minutes: int = 9585
    blocking_reasons: list[str] = Field(default_factory=list)
    note: str = (
        "Readiness checks historical data coverage, continuity and freshness only. "
        "A ready result does not indicate a profitable strategy or guarantee future performance."
    )



class MarketWideReadinessCandidate(BaseModel):
    scanner_candidate: MarketCandidate
    data_readiness: SelectionDataReadinessResponse | None = None
    readiness_error: str | None = None


class MarketWideReadinessResponse(BaseModel):
    generated_at_ms: int
    quote_currency: str
    universe_count: int
    ticker_count: int
    scanner_eligible_count: int
    scanner_rejected_count: int
    data_ready_count: int
    candidates: list[MarketWideReadinessCandidate]
    note: str = (
        "Scanner eligibility measures exchange status, ticker freshness, turnover and spread. "
        "Data readiness measures closed-candle coverage, continuity and freshness. "
        "Neither is a buy signal or a guarantee of profitability."
    )

