"""Conservative next-bar execution simulator and stress scenarios."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN

from sanny_crypto.backtest.models import (
    BacktestMetrics,
    BacktestRequest,
    BacktestScenarioResult,
    BacktestRunResponse,
    ReplayBar,
    ReplaySignal,
    ReplayTrade,
    SkippedSignal,
)

ZERO = Decimal("0")
ONE = Decimal("1")
BPS = Decimal("10000")
BAR_MS = 60_000


@dataclass
class _OpenPosition:
    signal: ReplaySignal
    decision_at_ms: int
    entry_index: int
    entry_at_ms: int
    entry_price: Decimal
    quantity: Decimal
    entry_notional: Decimal
    entry_fee: Decimal
    stop_price: Decimal
    target_price: Decimal


class BacktestEngine:
    def run(self, request: BacktestRequest, *, generated_at_ms: int | None = None) -> BacktestRunResponse:
        scenarios = [("baseline", request.slippage_bps_per_side, request.spread_bps_round_trip, ZERO)]
        if request.run_stress_scenarios:
            scenarios.extend([
                ("double_execution_costs", request.slippage_bps_per_side * 2,
                 request.spread_bps_round_trip * 2, ZERO),
                ("stop_gap_100bps", request.slippage_bps_per_side,
                 request.spread_bps_round_trip, Decimal("100")),
                ("combined_stress", request.slippage_bps_per_side * 2,
                 request.spread_bps_round_trip * 2, Decimal("100")),
            ])
        results = [
            self._run_scenario(request, name, slippage, spread, stop_gap)
            for name, slippage, spread, stop_gap in scenarios
        ]
        return BacktestRunResponse(
            pair=request.pair, bar_count=len(request.bars), signal_count=len(request.signals),
            scenarios=results,
        )

    def _run_scenario(
        self,
        request: BacktestRequest,
        name: str,
        slippage_bps: Decimal,
        spread_bps: Decimal,
        extra_stop_gap_bps: Decimal,
    ) -> BacktestScenarioResult:
        bars = request.bars
        signals = {signal.decision_at_ms: signal for signal in request.signals}
        cash = request.initial_capital_jpy
        peak_equity = cash
        maximum_drawdown = ZERO
        total_fees = ZERO
        position: _OpenPosition | None = None
        trades: list[ReplayTrade] = []
        skipped: list[SkippedSignal] = []
        equity_marks: list[Decimal] = [cash]
        holding_bars_total = 0
        loss_streak = max_loss_streak = 0
        previous_timestamp: int | None = None
        exit_cost_bps = slippage_bps + spread_bps / 2
        entry_cost_bps = exit_cost_bps
        fee_rate = request.fee_bps_per_side / BPS

        def record_trade(
            open_position: _OpenPosition, bar: ReplayBar, index: int,
            exit_reference: Decimal, reason: str, *, stop_gap: Decimal = ZERO,
        ) -> None:
            nonlocal cash, total_fees, loss_streak, max_loss_streak, holding_bars_total
            actual_exit_cost = exit_cost_bps + stop_gap
            exit_fill = exit_reference * (ONE - actual_exit_cost / BPS)
            gross = (exit_fill - open_position.entry_price) * open_position.quantity
            exit_notional = exit_fill * open_position.quantity
            exit_fee = exit_notional * fee_rate
            net = gross - open_position.entry_fee - exit_fee
            cash += exit_notional - exit_fee
            total_fees += open_position.entry_fee + exit_fee
            holding = max(1, index - open_position.entry_index + 1)
            holding_bars_total += holding
            trades.append(ReplayTrade(
                strategy=open_position.signal.strategy,
                entry_decision_at_ms=open_position.decision_at_ms,
                entry_at_ms=open_position.entry_at_ms,
                exit_at_ms=bar.timestamp_ms + BAR_MS,
                entry_price=open_position.entry_price,
                exit_price=exit_fill,
                quantity=open_position.quantity,
                entry_notional_jpy=open_position.entry_notional,
                gross_pnl_jpy=gross,
                entry_fee_jpy=open_position.entry_fee,
                exit_fee_jpy=exit_fee,
                total_fees_jpy=open_position.entry_fee + exit_fee,
                net_pnl_jpy=net,
                return_bps=net / open_position.entry_notional * BPS,
                holding_bars=holding,
                exit_reason=reason,
            ))
            if net < ZERO:
                loss_streak += 1
                max_loss_streak = max(max_loss_streak, loss_streak)
            else:
                loss_streak = 0

        for index, bar in enumerate(bars):
            gap_ms = 0 if previous_timestamp is None else bar.timestamp_ms - previous_timestamp
            had_position_at_decision = position is not None

            if position is not None:
                if gap_ms > BAR_MS * 2:
                    record_trade(position, bar, index, bar.open, "data_gap_exit", stop_gap=extra_stop_gap_bps)
                    position = None
                else:
                    stop_hit = bar.low <= position.stop_price
                    target_hit = bar.high >= position.target_price
                    if stop_hit:
                        # When both levels are touched in an OHLC candle, assume the adverse stop came first.
                        stop_reference = min(bar.open, position.stop_price)
                        gap_penalty = extra_stop_gap_bps if bar.open <= position.stop_price else ZERO
                        record_trade(position, bar, index, stop_reference, "stop_loss", stop_gap=gap_penalty)
                        position = None
                    elif target_hit:
                        record_trade(position, bar, index, position.target_price, "take_profit")
                        position = None
                    elif index - position.entry_index + 1 >= request.max_holding_bars:
                        record_trade(position, bar, index, bar.close, "time_exit")
                        position = None

            # Signals are known at the previous candle close and can only fill at this candle's open.
            if index > 0:
                decision_at = bars[index - 1].timestamp_ms + BAR_MS
                signal = signals.get(decision_at)
                if signal is not None:
                    if not signal.research_candidate_approved:
                        skipped.append(SkippedSignal(
                            decision_at_ms=decision_at, strategy=signal.strategy,
                            reason="research_candidate_not_approved",
                        ))
                    elif had_position_at_decision:
                        skipped.append(SkippedSignal(
                            decision_at_ms=decision_at, strategy=signal.strategy,
                            reason="position_was_open_at_signal_time",
                        ))
                    elif gap_ms > BAR_MS * 2:
                        skipped.append(SkippedSignal(
                            decision_at_ms=decision_at, strategy=signal.strategy,
                            reason="next_bar_missing_or_data_gap",
                        ))
                    else:
                        signal_close = bars[index - 1].close
                        gap_bps = (bar.open - signal_close) / signal_close * BPS
                        if gap_bps > request.maximum_entry_gap_bps:
                            skipped.append(SkippedSignal(
                                decision_at_ms=decision_at, strategy=signal.strategy,
                                reason="entry_gap_exceeds_limit",
                            ))
                        else:
                            equity_now = cash
                            risk_budget = equity_now * request.risk_per_trade_pct / 100
                            stop_fraction = signal.stop_distance_bps / BPS
                            risk_notional = risk_budget / stop_fraction
                            position_cap = equity_now * request.max_position_pct / 100
                            spendable = cash * (100 - request.cash_reserve_pct) / 100
                            spendable /= (ONE + fee_rate)
                            notional_cap = min(risk_notional, position_cap, spendable)
                            entry_fill = bar.open * (ONE + entry_cost_bps / BPS)
                            raw_quantity = notional_cap / entry_fill
                            quantity = (
                                (raw_quantity / signal.amount_step).to_integral_value(rounding=ROUND_DOWN)
                                * signal.amount_step
                            )
                            notional = quantity * entry_fill
                            entry_fee = notional * fee_rate
                            if quantity <= ZERO or quantity < signal.minimum_order_amount:
                                skipped.append(SkippedSignal(
                                    decision_at_ms=decision_at, strategy=signal.strategy,
                                    reason="proposed_quantity_below_minimum",
                                ))
                            elif notional + entry_fee > cash:
                                skipped.append(SkippedSignal(
                                    decision_at_ms=decision_at, strategy=signal.strategy,
                                    reason="insufficient_cash_after_fees",
                                ))
                            else:
                                cash -= notional + entry_fee
                                stop_price = entry_fill * (ONE - signal.stop_distance_bps / BPS)
                                target_price = entry_fill * (ONE + signal.target_distance_bps / BPS)
                                position = _OpenPosition(
                                    signal=signal, decision_at_ms=decision_at, entry_index=index,
                                    entry_at_ms=bar.timestamp_ms, entry_price=entry_fill,
                                    quantity=quantity, entry_notional=notional, entry_fee=entry_fee,
                                    stop_price=stop_price, target_price=target_price,
                                )
                                # Entry-bar OHLC cannot reveal which threshold happened first.
                                stop_hit = bar.low <= stop_price
                                target_hit = bar.high >= target_price
                                if stop_hit:
                                    record_trade(
                                        position, bar, index, min(bar.open, stop_price), "stop_loss",
                                        stop_gap=extra_stop_gap_bps if bar.open <= stop_price else ZERO,
                                    )
                                    position = None
                                elif target_hit:
                                    record_trade(position, bar, index, target_price, "take_profit")
                                    position = None

            mark_equity = cash
            if position is not None:
                estimated_exit = bar.close * (ONE - exit_cost_bps / BPS)
                mark_equity += position.quantity * estimated_exit
            peak_equity = max(peak_equity, mark_equity)
            drawdown = (peak_equity - mark_equity) / peak_equity * 100 if peak_equity > ZERO else ZERO
            maximum_drawdown = max(maximum_drawdown, drawdown)
            equity_marks.append(mark_equity)
            previous_timestamp = bar.timestamp_ms

        if position is not None:
            last_bar = bars[-1]
            record_trade(position, last_bar, len(bars) - 1, last_bar.close, "end_of_history")
            position = None
            equity_marks[-1] = cash
            peak_equity = max(peak_equity, cash)
            drawdown = (peak_equity - cash) / peak_equity * 100 if peak_equity > ZERO else ZERO
            maximum_drawdown = max(maximum_drawdown, drawdown)

        final_equity = cash
        net_pnl = final_equity - request.initial_capital_jpy
        net_return = net_pnl / request.initial_capital_jpy * 100
        winning = [trade.net_pnl_jpy for trade in trades if trade.net_pnl_jpy > ZERO]
        losing = [trade.net_pnl_jpy for trade in trades if trade.net_pnl_jpy < ZERO]
        gross_profit = sum(winning, ZERO)
        gross_loss = -sum(losing, ZERO)
        win_rate = Decimal(len(winning)) / Decimal(len(trades)) * 100 if trades else ZERO
        avg_win = gross_profit / len(winning) if winning else ZERO
        avg_loss = sum(losing, ZERO) / len(losing) if losing else ZERO
        profit_factor = gross_profit / gross_loss if gross_loss > ZERO else (None if not winning else Decimal("999"))
        expectancy = net_pnl / len(trades) if trades else ZERO
        first_open = bars[0].open
        last_close = bars[-1].close
        raw_buy_hold = (last_close / first_open - ONE) * 100
        round_trip_cost_pct = (
            request.fee_bps_per_side * 2 + slippage_bps * 2 + spread_bps
        ) / BPS * 100
        buy_hold = raw_buy_hold - round_trip_cost_pct
        exposure_pct = Decimal(holding_bars_total) / Decimal(len(bars)) * 100
        metrics = BacktestMetrics(
            initial_capital_jpy=request.initial_capital_jpy,
            final_equity_jpy=final_equity, net_pnl_jpy=net_pnl,
            net_return_pct=net_return, buy_and_hold_return_pct=buy_hold,
            maximum_drawdown_pct=maximum_drawdown, total_trades=len(trades),
            winning_trades=len(winning), losing_trades=len(losing),
            win_rate_pct=win_rate, average_win_jpy=avg_win, average_loss_jpy=avg_loss,
            profit_factor=profit_factor, expectancy_per_trade_jpy=expectancy,
            best_trade_jpy=max((trade.net_pnl_jpy for trade in trades), default=ZERO),
            worst_trade_jpy=min((trade.net_pnl_jpy for trade in trades), default=ZERO),
            total_fees_jpy=total_fees, exposure_time_pct=exposure_pct,
            maximum_consecutive_losses=max_loss_streak,
        )
        return BacktestScenarioResult(
            scenario=name, slippage_bps_per_side=slippage_bps,
            spread_bps_round_trip=spread_bps, extra_stop_gap_bps=extra_stop_gap_bps,
            metrics=metrics, trades=trades, skipped_signals=skipped,
            note=(
                "Signals are explicit historical inputs; each is executed no earlier than the next bar open. "
                "Same-bar stop/target ambiguity resolves to stop first. OHLC cannot recreate queue position "
                "or historical depth; stress runs vary costs and stop-gap penalties."
            ),
        )
