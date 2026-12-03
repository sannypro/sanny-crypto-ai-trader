"""Expanding-window walk-forward strategy selection on untouched future segments."""
from decimal import Decimal
from statistics import mean
from typing import Protocol, Sequence

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.backtest.engine import INTERVAL_MS, ShortTermBacktestEngine
from sanny_crypto.strategy.models import StrategyName
from sanny_crypto.selection.models import (
    AssetStrategyCandidate,
    WalkForwardFold,
    WalkForwardSelectionResponse,
)

ZERO = Decimal("0")
HUNDRED = Decimal("100")
STRATEGIES: tuple[StrategyName, ...] = ("trend_pullback", "confirmed_breakout")


class BacktestRunner(Protocol):
    def run(self, pair: str, strategy: StrategyName, frames, **kwargs): ...


class WalkForwardSelectionEngine:
    def __init__(
        self,
        backtest_engine: BacktestRunner | None = None,
        *,
        initial_train_fraction: Decimal = Decimal("0.65"),
        minimum_train_candles_1m: int = 930,
        minimum_test_candles_1m: int = 60,
        minimum_train_trades: int = 2,
        minimum_out_of_sample_trades: int = 2,
        minimum_out_of_sample_folds: int = 2,
        maximum_acceptable_drawdown_pct: Decimal = Decimal("5"),
        maximum_training_drawdown_pct: Decimal = Decimal("10"),
        drawdown_penalty: Decimal = Decimal("0.75"),
    ) -> None:
        if not Decimal("0.5") <= initial_train_fraction < Decimal("0.9"):
            raise ValueError("Initial train fraction must be between 0.5 and 0.9.")
        if min(
            minimum_train_candles_1m, minimum_test_candles_1m,
            minimum_train_trades, minimum_out_of_sample_trades,
            minimum_out_of_sample_folds,
        ) < 1:
            raise ValueError("Walk-forward minimum counts must be positive.")
        if maximum_acceptable_drawdown_pct <= ZERO or maximum_training_drawdown_pct <= ZERO:
            raise ValueError("Drawdown limits must be positive.")
        self.backtest_engine = backtest_engine or ShortTermBacktestEngine()
        self.initial_train_fraction = initial_train_fraction
        self.minimum_train_candles_1m = minimum_train_candles_1m
        self.minimum_test_candles_1m = minimum_test_candles_1m
        self.minimum_train_trades = minimum_train_trades
        self.minimum_out_of_sample_trades = minimum_out_of_sample_trades
        self.minimum_out_of_sample_folds = minimum_out_of_sample_folds
        self.maximum_acceptable_drawdown_pct = maximum_acceptable_drawdown_pct
        self.maximum_training_drawdown_pct = maximum_training_drawdown_pct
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
        factor = Decimal("1")
        for value in values:
            factor *= Decimal("1") + value / HUNDRED
        return (factor - Decimal("1")) * HUNDRED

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
        one_minute = list(frames.get("1min", []))
        if len(one_minute) < self.minimum_train_candles_1m + (
            self.minimum_out_of_sample_folds * self.minimum_test_candles_1m
        ):
            return AssetStrategyCandidate(
                pair=pair, state="insufficient_data", folds_evaluated=0,
                folds_passed=0, reasons=["insufficient_1m_history_for_two_walk_forward_folds"],
            )
        train_size = max(
            self.minimum_train_candles_1m,
            int(Decimal(len(one_minute)) * self.initial_train_fraction),
        )
        test_size = (len(one_minute) - train_size) // self.minimum_out_of_sample_folds
        if test_size < self.minimum_test_candles_1m:
            return AssetStrategyCandidate(
                pair=pair, state="insufficient_data", folds_evaluated=0,
                folds_passed=0, reasons=["out_of_sample_windows_are_too_short"],
            )

        fold_reports: list[WalkForwardFold] = []
        for fold_index in range(self.minimum_out_of_sample_folds):
            test_start_index = train_size + fold_index * test_size
            test_end_index = min(test_start_index + test_size, len(one_minute))
            if test_end_index - test_start_index < self.minimum_test_candles_1m:
                continue

            oos_start_ms = one_minute[test_start_index].timestamp
            oos_end_ms = one_minute[test_end_index - 1].timestamp + INTERVAL_MS["1min"]
            train_frames = self._slice_by_close(frames, oos_start_ms)
            oos_frames = self._slice_by_close(frames, oos_end_ms)
            train_counts_ok = all(len(train_frames[name]) >= 60 for name in ("1min", "5min", "15min"))
            oos_counts_ok = all(len(oos_frames[name]) >= 60 for name in ("1min", "5min", "15min"))
            if not train_counts_ok or not oos_counts_ok:
                fold_reports.append(WalkForwardFold(
                    fold_index=fold_index + 1,
                    training_start_ms=one_minute[0].timestamp,
                    training_end_ms=oos_start_ms,
                    out_of_sample_start_ms=oos_start_ms,
                    out_of_sample_end_ms=oos_end_ms,
                    state="insufficient_data",
                    reasons=["one_or_more_timeframes_have_less_than_60_closed_candles"],
                ))
                continue

            training_runs = []
            for strategy in STRATEGIES:
                result = self.backtest_engine.run(
                    pair, strategy, train_frames,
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
                ):
                    score = metrics.total_return_pct - self.drawdown_penalty * metrics.max_drawdown_pct
                    training_runs.append((score, strategy, metrics))

            if not training_runs:
                fold_reports.append(WalkForwardFold(
                    fold_index=fold_index + 1,
                    training_start_ms=one_minute[0].timestamp,
                    training_end_ms=oos_start_ms,
                    out_of_sample_start_ms=oos_start_ms,
                    out_of_sample_end_ms=oos_end_ms,
                    state="no_training_candidate",
                    reasons=["no_strategy_cleared_training_return_trade_and_drawdown_hurdles"],
                ))
                continue

            training_runs.sort(key=lambda item: (item[0], item[2].total_return_pct), reverse=True)
            train_score, selected_strategy, train_metrics = training_runs[0]
            oos_result = self.backtest_engine.run(
                pair, selected_strategy, oos_frames,
                initial_capital_jpy=initial_capital_jpy,
                taker_fee_bps_per_side=taker_fee_bps_per_side,
                slippage_bps_per_side=slippage_bps_per_side,
                spread_cost_buffer_bps=spread_cost_buffer_bps,
                quantity_step=quantity_step,
                max_holding_bars=max_holding_bars,
                fee_source=fee_source,
                trade_start_timestamp_ms=oos_start_ms,
                include_stress_scenarios=False,
            )
            oos = oos_result.metrics
            reasons: list[str] = []
            if oos.total_trades < self.minimum_out_of_sample_trades:
                reasons.append("too_few_out_of_sample_trades")
            if oos.total_return_pct <= ZERO:
                reasons.append("out_of_sample_net_return_not_positive")
            if oos.max_drawdown_pct > self.maximum_acceptable_drawdown_pct:
                reasons.append("out_of_sample_drawdown_above_limit")
            if oos.profit_factor is None:
                if oos.winning_trades == 0 or oos.losing_trades > 0:
                    reasons.append("out_of_sample_profit_factor_not_above_one")
            elif oos.profit_factor <= Decimal("1"):
                reasons.append("out_of_sample_profit_factor_not_above_one")
            fold_reports.append(WalkForwardFold(
                fold_index=fold_index + 1,
                training_start_ms=one_minute[0].timestamp,
                training_end_ms=oos_start_ms,
                out_of_sample_start_ms=oos_start_ms,
                out_of_sample_end_ms=oos_end_ms,
                training_selected_strategy=selected_strategy,
                training_return_pct=train_metrics.total_return_pct,
                training_drawdown_pct=train_metrics.max_drawdown_pct,
                out_of_sample_return_pct=oos.total_return_pct,
                out_of_sample_drawdown_pct=oos.max_drawdown_pct,
                out_of_sample_trades=oos.total_trades,
                out_of_sample_profit_factor=oos.profit_factor,
                state="passed" if not reasons else "failed",
                reasons=reasons,
            ))

        valid_folds = [fold for fold in fold_reports if fold.training_selected_strategy is not None]
        passed_folds = [fold for fold in fold_reports if fold.state == "passed"]
        selected_strategy: StrategyName | None = None
        reasons: list[str] = []
        if len(valid_folds) < self.minimum_out_of_sample_folds:
            reasons.append("not_enough_walk_forward_folds_with_training_candidate")
        elif len(passed_folds) != self.minimum_out_of_sample_folds:
            reasons.append("one_or_more_out_of_sample_folds_failed")
        else:
            selected_names = {fold.training_selected_strategy for fold in valid_folds}
            if len(selected_names) != 1:
                reasons.append("strategy_selection_not_stable_across_folds")
            else:
                selected_strategy = next(iter(selected_names))
        returns = [
            fold.out_of_sample_return_pct for fold in passed_folds
            if fold.out_of_sample_return_pct is not None
        ]
        drawdowns = [
            fold.out_of_sample_drawdown_pct for fold in passed_folds
            if fold.out_of_sample_drawdown_pct is not None
        ]
        compounded = self._compound_returns(returns) if returns else None
        mean_return = (
            sum(returns, ZERO) / Decimal(len(returns)) if returns else None
        )
        worst_drawdown = max(drawdowns) if drawdowns else None
        score = (
            compounded - self.drawdown_penalty * worst_drawdown
            if compounded is not None and worst_drawdown is not None else None
        )
        if selected_strategy is not None and (compounded is None or compounded <= ZERO or score is None or score <= ZERO):
            reasons.append("aggregate_oos_return_after_drawdown_penalty_not_positive")
            selected_strategy = None
        state = "passed" if selected_strategy is not None and not reasons else "rejected"
        return AssetStrategyCandidate(
            pair=pair, state=state, selected_strategy=selected_strategy,
            folds_evaluated=len(fold_reports), folds_passed=len(passed_folds),
            mean_out_of_sample_return_pct=mean_return,
            compounded_out_of_sample_return_pct=compounded,
            worst_out_of_sample_drawdown_pct=worst_drawdown,
            total_out_of_sample_trades=sum(fold.out_of_sample_trades for fold in fold_reports),
            selection_score=score,
            reasons=reasons, folds=fold_reports,
        )

    def select_market(
        self,
        candidates: list[AssetStrategyCandidate],
        *,
        generated_at_ms: int,
        total_scanner_eligible_pairs: int,
    ) -> WalkForwardSelectionResponse:
        ranked = sorted(
            candidates,
            key=lambda item: (
                item.state == "passed",
                item.selection_score if item.selection_score is not None else Decimal("-999999"),
                item.compounded_out_of_sample_return_pct
                if item.compounded_out_of_sample_return_pct is not None else Decimal("-999999"),
            ),
            reverse=True,
        )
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
            minimum_out_of_sample_folds=self.minimum_out_of_sample_folds,
            maximum_acceptable_drawdown_pct=self.maximum_acceptable_drawdown_pct,
            candidates=ranked,
            no_trade_recommendation=winner is None,
        )
