"""Conservative expanding-window walk-forward selection on untouched future segments."""
from collections import Counter
from decimal import Decimal
from typing import Protocol, Sequence

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.backtest.engine import INTERVAL_MS, ShortTermBacktestEngine
from sanny_crypto.selection.models import (
    AssetStrategyCandidate,
    WalkForwardFold,
    WalkForwardSelectionResponse,
)
from sanny_crypto.strategy.models import StrategyName

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
STRATEGIES: tuple[StrategyName, ...] = ("trend_pullback", "confirmed_breakout")
STRESS_SCENARIO_NAME = "flash_crash_stop_gap"


class BacktestRunner(Protocol):
    def run(self, pair: str, strategy: StrategyName, frames, **kwargs): ...


class WalkForwardSelectionEngine:
    """Selects only after repeated chronological OOS checks; otherwise recommends no trade."""

    def __init__(
        self,
        backtest_engine: BacktestRunner | None = None,
        *,
        minimum_train_candles_1m: int = 6000,
        minimum_test_candles_1m: int = 720,
        minimum_train_trades: int = 12,
        minimum_out_of_sample_trades: int = 5,
        minimum_out_of_sample_folds: int = 5,
        minimum_positive_out_of_sample_folds: int = 4,
        minimum_total_out_of_sample_trades: int = 25,
        maximum_acceptable_drawdown_pct: Decimal = Decimal("3"),
        maximum_training_drawdown_pct: Decimal = Decimal("6"),
        minimum_training_profit_factor: Decimal = Decimal("1.05"),
        minimum_out_of_sample_profit_factor: Decimal = Decimal("1.05"),
        minimum_strategy_consistency_pct: Decimal = Decimal("100"),
        maximum_stress_drawdown_pct: Decimal = Decimal("6"),
        minimum_stress_return_pct: Decimal = Decimal("-2.5"),
        drawdown_penalty: Decimal = Decimal("0.75"),
    ) -> None:
        integer_limits = (
            minimum_train_candles_1m, minimum_test_candles_1m,
            minimum_train_trades, minimum_out_of_sample_trades,
            minimum_out_of_sample_folds, minimum_positive_out_of_sample_folds,
            minimum_total_out_of_sample_trades,
        )
        if min(integer_limits) < 1:
            raise ValueError("Walk-forward minimum counts must be positive.")
        if minimum_positive_out_of_sample_folds > minimum_out_of_sample_folds:
            raise ValueError("Positive OOS fold requirement cannot exceed total folds.")
        if maximum_acceptable_drawdown_pct <= ZERO or maximum_training_drawdown_pct <= ZERO:
            raise ValueError("Training and OOS drawdown limits must be positive.")
        if maximum_stress_drawdown_pct <= ZERO or drawdown_penalty < ZERO:
            raise ValueError("Stress drawdown limit and drawdown penalty are invalid.")
        if minimum_training_profit_factor <= ONE or minimum_out_of_sample_profit_factor <= ONE:
            raise ValueError("Profit-factor hurdles must be greater than one.")
        if not ZERO < minimum_strategy_consistency_pct <= HUNDRED:
            raise ValueError("Strategy consistency requirement must be within (0, 100].")
        self.backtest_engine = backtest_engine or ShortTermBacktestEngine()
        self.minimum_train_candles_1m = minimum_train_candles_1m
        self.minimum_test_candles_1m = minimum_test_candles_1m
        self.minimum_train_trades = minimum_train_trades
        self.minimum_out_of_sample_trades = minimum_out_of_sample_trades
        self.minimum_out_of_sample_folds = minimum_out_of_sample_folds
        self.minimum_positive_out_of_sample_folds = minimum_positive_out_of_sample_folds
        self.minimum_total_out_of_sample_trades = minimum_total_out_of_sample_trades
        self.maximum_acceptable_drawdown_pct = maximum_acceptable_drawdown_pct
        self.maximum_training_drawdown_pct = maximum_training_drawdown_pct
        self.minimum_training_profit_factor = minimum_training_profit_factor
        self.minimum_out_of_sample_profit_factor = minimum_out_of_sample_profit_factor
        self.minimum_strategy_consistency_pct = minimum_strategy_consistency_pct
        self.maximum_stress_drawdown_pct = maximum_stress_drawdown_pct
        self.minimum_stress_return_pct = minimum_stress_return_pct
        self.drawdown_penalty = drawdown_penalty

    @staticmethod
    def _slice_by_close(
        frames: dict[str, Sequence[AnalysisCandle]], end_timestamp_ms: int
    ) -> dict[str, list[AnalysisCandle]]:
        return {
            interval: [
                candle for candle in frames.get(interval, [])
                if candle.timestamp + INTERVAL_MS[interval] <= end_timestamp_ms
            ]
            for interval in ("1min", "5min", "15min")
        }

    @staticmethod
    def _compound_returns(values: list[Decimal]) -> Decimal:
        factor = ONE
        for value in values:
            factor *= ONE + value / HUNDRED
        return (factor - ONE) * HUNDRED

    @staticmethod
    def _effective_profit_factor(metrics) -> Decimal:
        # Undefined PF (including a zero-loss sample) is not evidence of a
        # robust edge. Fail closed instead of treating it as infinite.
        return metrics.profit_factor if metrics.profit_factor is not None else ZERO

    @staticmethod
    def _frame_is_valid(pair: str, interval: str, rows: Sequence[AnalysisCandle]) -> bool:
        if not rows:
            return False
        duration = INTERVAL_MS[interval]
        for index, candle in enumerate(rows):
            if candle.pair != pair.lower() or candle.interval != interval or candle.is_closed is not True:
                return False
            if index:
                delta = candle.timestamp - rows[index - 1].timestamp
                if delta <= 0 or delta > duration * 3:
                    return False
        return True

    def evaluate_pair(
        self,
        pair: str,
        frames: dict[str, Sequence[AnalysisCandle]],
        *,
        initial_capital_jpy: Decimal = Decimal("100000"),
        taker_fee_bps_per_side: Decimal = Decimal("12"),
        slippage_bps_per_side: Decimal = Decimal("5"),
        spread_cost_buffer_bps: Decimal = Decimal("10"),
        quantity_step: Decimal = Decimal("0.00000001"),
        max_holding_bars: int = 30,
        fee_source: str = "configured_assumption",
    ) -> AssetStrategyCandidate:
        normalized_pair = pair.strip().lower()
        one_minute = list(frames.get("1min", []))
        required_history = (
            self.minimum_train_candles_1m
            + self.minimum_out_of_sample_folds * self.minimum_test_candles_1m
        )
        if len(one_minute) < required_history:
            return AssetStrategyCandidate(
                pair=normalized_pair, state="insufficient_data", folds_evaluated=0,
                folds_passed=0,
                reasons=[f"requires_at_least_{required_history}_closed_1m_candles"],
            )
        for interval in ("1min", "5min", "15min"):
            if not self._frame_is_valid(normalized_pair, interval, frames.get(interval, [])):
                return AssetStrategyCandidate(
                    pair=normalized_pair, state="insufficient_data", folds_evaluated=0,
                    folds_passed=0, reasons=[f"invalid_or_unclosed_{interval}_candle_history"],
                )

        # Use the most recent sample; folds are expanding and their test windows do not overlap.
        test_size = self.minimum_test_candles_1m
        train_size = len(one_minute) - self.minimum_out_of_sample_folds * test_size
        if train_size < self.minimum_train_candles_1m:
            return AssetStrategyCandidate(
                pair=normalized_pair, state="insufficient_data", folds_evaluated=0,
                folds_passed=0, reasons=["not_enough_training_history_after_oos_reservation"],
            )

        fold_reports: list[WalkForwardFold] = []
        strategy_trials = 0
        for fold_index in range(self.minimum_out_of_sample_folds):
            test_start_index = train_size + fold_index * test_size
            test_end_index = test_start_index + test_size
            oos_start_ms = one_minute[test_start_index].timestamp
            oos_end_ms = one_minute[test_end_index - 1].timestamp + INTERVAL_MS["1min"]
            train_frames = self._slice_by_close(frames, oos_start_ms)
            oos_frames = self._slice_by_close(frames, oos_end_ms)
            training_start_ms = one_minute[0].timestamp
            # Require indicator warm-up history on every timeframe. The 15m
            # window is naturally shorter, but includes the complete expanding
            # training history before each OOS boundary.
            minimum_bars = {"1min": 60, "5min": 60, "15min": 60}
            train_counts_ok = all(
                len(train_frames[name]) >= minimum_bars[name]
                for name in ("1min", "5min", "15min")
            )
            oos_counts_ok = all(
                len(oos_frames[name]) >= minimum_bars[name]
                for name in ("1min", "5min", "15min")
            )
            if not train_counts_ok or not oos_counts_ok:
                fold_reports.append(WalkForwardFold(
                    fold_index=fold_index + 1,
                    training_start_ms=training_start_ms,
                    training_end_ms=oos_start_ms,
                    out_of_sample_start_ms=oos_start_ms,
                    out_of_sample_end_ms=oos_end_ms,
                    state="insufficient_data",
                    reasons=["one_or_more_timeframes_have_insufficient_closed_candles"],
                ))
                continue

            training_runs = []
            for strategy in STRATEGIES:
                strategy_trials += 1
                result = self.backtest_engine.run(
                    normalized_pair, strategy, train_frames,
                    initial_capital_jpy=initial_capital_jpy,
                    taker_fee_bps_per_side=taker_fee_bps_per_side,
                    slippage_bps_per_side=slippage_bps_per_side,
                    spread_cost_buffer_bps=spread_cost_buffer_bps,
                    quantity_step=quantity_step,
                    max_holding_bars=max_holding_bars,
                    fee_source=fee_source,
                    include_stress_scenarios=False,
                )
                metrics = result.metrics
                if (
                    metrics.total_trades >= self.minimum_train_trades
                    and metrics.total_return_pct > ZERO
                    and metrics.max_drawdown_pct <= self.maximum_training_drawdown_pct
                    and self._effective_profit_factor(metrics) >= self.minimum_training_profit_factor
                ):
                    score = metrics.total_return_pct - self.drawdown_penalty * metrics.max_drawdown_pct
                    training_runs.append((score, strategy, metrics))

            if not training_runs:
                fold_reports.append(WalkForwardFold(
                    fold_index=fold_index + 1,
                    training_start_ms=training_start_ms,
                    training_end_ms=oos_start_ms,
                    out_of_sample_start_ms=oos_start_ms,
                    out_of_sample_end_ms=oos_end_ms,
                    training_strategies_tested=len(STRATEGIES),
                    state="no_training_candidate",
                    reasons=["no_strategy_cleared_training_return_trade_drawdown_and_profit_factor_hurdles"],
                ))
                continue

            training_runs.sort(
                key=lambda item: (
                    item[0], self._effective_profit_factor(item[2]),
                    -item[2].max_drawdown_pct,
                ),
                reverse=True,
            )
            _, selected_strategy, train_metrics = training_runs[0]
            oos_result = self.backtest_engine.run(
                normalized_pair, selected_strategy, oos_frames,
                initial_capital_jpy=initial_capital_jpy,
                taker_fee_bps_per_side=taker_fee_bps_per_side,
                slippage_bps_per_side=slippage_bps_per_side,
                spread_cost_buffer_bps=spread_cost_buffer_bps,
                quantity_step=quantity_step,
                max_holding_bars=max_holding_bars,
                fee_source=fee_source,
                trade_start_timestamp_ms=oos_start_ms,
                include_stress_scenarios=True,
            )
            oos = oos_result.metrics
            stress = next(
                (item for item in oos_result.stress_scenarios if item.scenario == STRESS_SCENARIO_NAME),
                None,
            )
            reasons: list[str] = []
            if oos.total_trades < self.minimum_out_of_sample_trades:
                reasons.append("too_few_out_of_sample_trades")
            if oos.total_return_pct <= ZERO:
                reasons.append("out_of_sample_net_return_not_positive")
            if oos.max_drawdown_pct > self.maximum_acceptable_drawdown_pct:
                reasons.append("out_of_sample_drawdown_above_limit")
            if self._effective_profit_factor(oos) < self.minimum_out_of_sample_profit_factor:
                reasons.append("out_of_sample_profit_factor_below_hurdle")
            if stress is None:
                reasons.append("flash_crash_stress_result_missing")
            elif stress.max_drawdown_pct > self.maximum_stress_drawdown_pct:
                reasons.append("flash_crash_stress_drawdown_above_limit")
            elif stress.total_return_pct < self.minimum_stress_return_pct:
                reasons.append("flash_crash_stress_return_below_floor")

            fold_reports.append(WalkForwardFold(
                fold_index=fold_index + 1,
                training_start_ms=training_start_ms,
                training_end_ms=oos_start_ms,
                out_of_sample_start_ms=oos_start_ms,
                out_of_sample_end_ms=oos_end_ms,
                training_strategies_tested=len(STRATEGIES),
                training_selected_strategy=selected_strategy,
                training_return_pct=train_metrics.total_return_pct,
                training_drawdown_pct=train_metrics.max_drawdown_pct,
                out_of_sample_return_pct=oos.total_return_pct,
                out_of_sample_drawdown_pct=oos.max_drawdown_pct,
                out_of_sample_trades=oos.total_trades,
                out_of_sample_profit_factor=oos.profit_factor,
                stress_return_pct=stress.total_return_pct if stress is not None else None,
                stress_drawdown_pct=stress.max_drawdown_pct if stress is not None else None,
                state="passed" if not reasons else "failed",
                reasons=reasons,
            ))

        valid_folds = [
            fold for fold in fold_reports if fold.training_selected_strategy is not None
        ]
        passed_folds = [fold for fold in fold_reports if fold.state == "passed"]
        returns = [
            fold.out_of_sample_return_pct for fold in fold_reports
            if fold.out_of_sample_return_pct is not None
        ]
        drawdowns = [
            fold.out_of_sample_drawdown_pct for fold in fold_reports
            if fold.out_of_sample_drawdown_pct is not None
        ]
        stress_returns = [
            fold.stress_return_pct for fold in fold_reports
            if fold.stress_return_pct is not None
        ]
        stress_drawdowns = [
            fold.stress_drawdown_pct for fold in fold_reports
            if fold.stress_drawdown_pct is not None
        ]
        compounded = self._compound_returns(returns) if returns else None
        mean_return = sum(returns, ZERO) / Decimal(len(returns)) if returns else None
        worst_drawdown = max(drawdowns) if drawdowns else None
        worst_stress_drawdown = max(stress_drawdowns) if stress_drawdowns else None
        worst_stress_return = min(stress_returns) if stress_returns else None
        positive_folds = sum(value > ZERO for value in returns)
        selected_counts = Counter(
            fold.training_selected_strategy for fold in valid_folds
        )
        consistency = (
            Decimal(max(selected_counts.values())) / Decimal(len(valid_folds)) * HUNDRED
            if valid_folds else None
        )
        most_common_strategy = selected_counts.most_common(1)[0][0] if selected_counts else None
        reasons: list[str] = []
        if len(valid_folds) < self.minimum_out_of_sample_folds:
            reasons.append("not_enough_folds_with_training_candidate")
        if len(passed_folds) < self.minimum_positive_out_of_sample_folds:
            reasons.append("too_few_out_of_sample_folds_passed")
        if positive_folds < self.minimum_positive_out_of_sample_folds:
            reasons.append("too_few_positive_out_of_sample_folds")
        total_oos_trades = sum(fold.out_of_sample_trades for fold in fold_reports)
        if total_oos_trades < self.minimum_total_out_of_sample_trades:
            reasons.append("total_out_of_sample_trade_count_below_minimum")
        if consistency is None or consistency < self.minimum_strategy_consistency_pct:
            reasons.append("training_strategy_selection_not_stable")
        if compounded is None or compounded <= ZERO:
            reasons.append("compounded_out_of_sample_return_not_positive")
        if worst_drawdown is None or worst_drawdown > self.maximum_acceptable_drawdown_pct:
            reasons.append("worst_out_of_sample_drawdown_above_limit")
        if worst_stress_drawdown is None or worst_stress_drawdown > self.maximum_stress_drawdown_pct:
            reasons.append("worst_stress_drawdown_above_limit")
        if worst_stress_return is None or worst_stress_return < self.minimum_stress_return_pct:
            reasons.append("worst_stress_return_below_floor")

        score = (
            compounded - self.drawdown_penalty * worst_drawdown
            if compounded is not None and worst_drawdown is not None else None
        )
        selected_strategy = most_common_strategy if not reasons else None
        state = "passed" if selected_strategy is not None else (
            "insufficient_data" if len(valid_folds) == 0 else "rejected"
        )
        return AssetStrategyCandidate(
            pair=normalized_pair,
            state=state,
            selected_strategy=selected_strategy,
            folds_evaluated=len(fold_reports),
            folds_passed=len(passed_folds),
            positive_out_of_sample_folds=positive_folds,
            strategy_consistency_pct=consistency,
            mean_out_of_sample_return_pct=mean_return,
            compounded_out_of_sample_return_pct=compounded,
            worst_out_of_sample_drawdown_pct=worst_drawdown,
            worst_stress_drawdown_pct=worst_stress_drawdown,
            worst_stress_return_pct=worst_stress_return,
            total_out_of_sample_trades=total_oos_trades,
            strategy_trials=strategy_trials,
            selection_score=score,
            reasons=reasons,
            folds=fold_reports,
        )

    def select_market(
        self,
        candidates: list[AssetStrategyCandidate],
        *,
        generated_at_ms: int,
        total_scanner_eligible_pairs: int,
    ) -> WalkForwardSelectionResponse:
        ranked = [
            candidate
            for _, candidate in sorted(
                enumerate(candidates),
                key=lambda indexed: (
                    indexed[1].scanner_rank
                    if indexed[1].scanner_rank is not None
                    else indexed[0] + 1
                ),
            )
        ]
        # OOS return is a pass/fail gate only. When multiple pairs pass, use the
        # scanner's pre-validation liquidity/data-quality rank, not OOS return,
        # to avoid selecting the luckiest result among multiple test samples.
        winner = next((item for item in ranked if item.state == "passed"), None)
        return WalkForwardSelectionResponse(
            generated_at_ms=generated_at_ms,
            status="selected" if winner else (
                "insufficient_data" if ranked and all(item.state == "insufficient_data" for item in ranked)
                else "no_strategy_passed"
            ),
            selected_pair=winner.pair if winner else None,
            selected_strategy=winner.selected_strategy if winner else None,
            total_scanner_eligible_pairs=total_scanner_eligible_pairs,
            pairs_evaluated=len(ranked),
            strategy_trials_evaluated=sum(item.strategy_trials for item in ranked),
            candidates=ranked,
            no_trade_recommendation=winner is None,
        )
