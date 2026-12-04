"""No-lookahead long-only spot backtest with conservative fills and stress cases."""
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_DOWN
from typing import Sequence
from zoneinfo import ZoneInfo
import time

from sanny_crypto.analysis.engine import TechnicalIndicatorEngine
from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.intelligence.engine import MarketIntelligenceEngine
from sanny_crypto.intelligence.models import MarketIntelligenceResponse
from sanny_crypto.strategy.models import StrategyName
from sanny_crypto.backtest.models import (
    BacktestMetrics,
    BacktestResponse,
    BacktestTrade,
    StressScenarioResult,
)

ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
TEN_THOUSAND = Decimal("10000")
INTERVAL_MS = {"1min": 60_000, "5min": 300_000, "15min": 900_000}
INTELLIGENCE_CONTEXT_CANDLES = 250


@dataclass(frozen=True)
class _Setup:
    signal_index: int
    stop_price: Decimal
    target_price: Decimal


@dataclass
class _Position:
    setup: _Setup
    entry_index: int
    entry_reference: Decimal
    entry_fill: Decimal
    quantity: Decimal
    entry_fee: Decimal
    entry_execution_cost: Decimal
    entry_cash_outflow: Decimal
    holding_bars: int = 0


@dataclass(frozen=True)
class _Scenario:
    name: str
    fee_multiplier: Decimal = ONE
    slippage_multiplier: Decimal = ONE
    spread_multiplier: Decimal = ONE
    stop_gap_penalty_bps: Decimal = ZERO


class ShortTermBacktestEngine:
    def __init__(
        self,
        *,
        risk_per_trade_pct: Decimal = Decimal("0.5"),
        maximum_daily_loss_pct: Decimal = Decimal("2"),
        maximum_position_pct: Decimal = Decimal("20"),
        maximum_trades_per_day: int = 8,
        maximum_consecutive_losses: int = 3,
        loss_cooldown_seconds: int = 1800,
    ) -> None:
        self.risk_per_trade_pct = risk_per_trade_pct
        self.maximum_daily_loss_pct = maximum_daily_loss_pct
        self.maximum_position_pct = maximum_position_pct
        self.maximum_trades_per_day = maximum_trades_per_day
        self.maximum_consecutive_losses = maximum_consecutive_losses
        self.loss_cooldown_seconds = loss_cooldown_seconds
        self.indicators = TechnicalIndicatorEngine()
        self.intelligence = MarketIntelligenceEngine()

    @staticmethod
    def _floor_step(value: Decimal, step: Decimal) -> Decimal:
        return (value / step).to_integral_value(rounding=ROUND_DOWN) * step

    @staticmethod
    def _intelligence_context(
        candles: Sequence[AnalysisCandle], end_index: int
    ) -> Sequence[AnalysisCandle]:
        """Bound rolling context; 250 bars covers EMA50/ADX14/volatility/volume warm-up."""
        start = max(0, end_index + 1 - INTELLIGENCE_CONTEXT_CANDLES)
        return candles[start : end_index + 1]


    @staticmethod
    def _validate_frames(pair: str, frames: dict[str, Sequence[AnalysisCandle]]) -> None:
        for interval in ("1min", "5min", "15min"):
            candles = list(frames.get(interval, []))
            if len(candles) < 60:
                raise ValueError(f"At least 60 closed {interval} candles are required.")
            if any(
                candle.pair != pair.lower()
                or candle.interval != interval
                or candle.is_closed is not True
                for candle in candles
            ):
                raise ValueError(f"{interval} data must contain only closed candles for {pair}.")
            if any(candles[i].timestamp >= candles[i + 1].timestamp for i in range(len(candles) - 1)):
                raise ValueError(f"{interval} candle timestamps must be strictly increasing.")
            duration = INTERVAL_MS[interval]
            if any(
                candles[i + 1].timestamp - candles[i].timestamp > duration * 3
                for i in range(len(candles) - 1)
            ):
                raise ValueError(f"{interval} history contains a large candle gap.")
            TechnicalIndicatorEngine._validate(candles)

    def _signal_setups(
        self,
        strategy: StrategyName,
        frames: dict[str, Sequence[AnalysisCandle]],
    ) -> dict[int, _Setup]:
        one = list(frames["1min"])
        five = list(frames["5min"])
        fifteen = list(frames["15min"])
        points_1m = self.indicators.calculate(one)
        close_5m = [item.timestamp + INTERVAL_MS["5min"] for item in five]
        close_15m = [item.timestamp + INTERVAL_MS["15min"] for item in fifteen]
        intel_5m_cache: dict[int, MarketIntelligenceResponse] = {}
        intel_15m_cache: dict[int, MarketIntelligenceResponse] = {}
        setups: dict[int, _Setup] = {}

        from bisect import bisect_right

        for index in range(60, len(one) - 1):
            signal_candle = one[index]
            signal_close_ms = signal_candle.timestamp + INTERVAL_MS["1min"]
            idx5 = bisect_right(close_5m, signal_close_ms) - 1
            idx15 = bisect_right(close_15m, signal_close_ms) - 1
            if idx5 < 59 or idx15 < 59:
                continue
            if signal_close_ms - close_5m[idx5] > 2 * INTERVAL_MS["5min"]:
                continue
            if signal_close_ms - close_15m[idx15] > 2 * INTERVAL_MS["15min"]:
                continue

            if idx5 not in intel_5m_cache:
                intel_5m_cache[idx5] = self.intelligence.analyze(self._intelligence_context(five, idx5))
            if idx15 not in intel_15m_cache:
                intel_15m_cache[idx15] = self.intelligence.analyze(self._intelligence_context(fifteen, idx15))
            intel5 = intel_5m_cache[idx5]
            intel15 = intel_15m_cache[idx15]
            point = points_1m[index]
            previous_point = points_1m[index - 1]
            if point.atr_14 is None or point.atr_14 <= ZERO:
                continue

            one_intel = self.intelligence.analyze(self._intelligence_context(one, index))
            higher_regimes = {intel5.market_regime, intel15.market_regime}
            high_volatility = any(
                item.volatility_regime == "high" for item in (one_intel, intel5, intel15)
            )

            if strategy in {"trend_pullback", "confirmed_breakout"}:
                if (
                    intel5.market_regime != "bullish"
                    or intel15.market_regime != "bullish"
                    or high_volatility
                ):
                    continue
                if strategy == "trend_pullback":
                    signal = (
                        point.ema_9 is not None and point.ema_21 is not None
                        and point.ema_9 > point.ema_21
                        and signal_candle.close > point.ema_21
                        and point.rsi_14 is not None
                        and Decimal("45") <= point.rsi_14 <= Decimal("70")
                        and point.macd_histogram is not None and point.macd_histogram > ZERO
                        and one_intel.volume_ratio is not None
                        and one_intel.volume_ratio >= Decimal("0.8")
                    )
                else:
                    signal = one_intel.breakout.status == "bullish_confirmed"
            elif strategy == "mean_reversion":
                range_regime = (
                    higher_regimes <= {"sideways", "transitional"}
                    and "sideways" in higher_regimes
                )
                lower_band = point.bollinger_lower
                recent_lower_touch = any(
                    points_1m[offset].bollinger_lower is not None
                    and one[offset].low <= points_1m[offset].bollinger_lower
                    for offset in range(max(0, index - 2), index + 1)
                )
                signal = (
                    range_regime
                    and not high_volatility
                    and point.rsi_14 is not None
                    and previous_point.rsi_14 is not None
                    and Decimal("25") <= point.rsi_14 <= Decimal("45")
                    and point.rsi_14 > previous_point.rsi_14
                    and lower_band is not None
                    and signal_candle.close > lower_band
                    and recent_lower_touch
                    and signal_candle.close > signal_candle.open
                    and one_intel.volume_ratio is not None
                    and one_intel.volume_ratio >= Decimal("0.8")
                )
            elif strategy == "dip_buying":
                recent_lower_touch = any(
                    points_1m[offset].bollinger_lower is not None
                    and one[offset].low <= points_1m[offset].bollinger_lower
                    for offset in range(max(0, index - 2), index + 1)
                )
                minimum_rsi = Decimal("30") if high_volatility else Decimal("20")
                maximum_rsi = Decimal("32") if high_volatility else Decimal("40")
                minimum_volume = Decimal("1.5") if high_volatility else Decimal("1.0")
                signal = (
                    recent_lower_touch
                    and point.rsi_14 is not None
                    and previous_point.rsi_14 is not None
                    and minimum_rsi <= point.rsi_14 <= maximum_rsi
                    and point.rsi_14 > previous_point.rsi_14
                    and point.ema_9 is not None
                    and signal_candle.close > point.ema_9
                    and signal_candle.close > one[index - 1].high
                    and signal_candle.close > signal_candle.open
                    and one_intel.volume_ratio is not None
                    and one_intel.volume_ratio >= minimum_volume
                )
            else:
                signal = False
            if not signal:
                continue

            stop_multiple = Decimal("1.2") if strategy == "dip_buying" else ONE
            target_multiple = Decimal("1.8") if strategy == "dip_buying" else Decimal("1.5")
            stop = signal_candle.close - point.atr_14 * stop_multiple
            target = signal_candle.close + point.atr_14 * target_multiple
            if stop <= ZERO:
                continue
            setups[index] = _Setup(index, stop, target)
        return setups

    @staticmethod
    def _metrics(
        initial: Decimal,
        ending: Decimal,
        trades: list[BacktestTrade],
        equity_curve: list[Decimal],
        bars_in_market: int,
        total_bars: int,
        total_fees: Decimal,
        execution_costs: Decimal,
        buy_hold_return: Decimal,
        daily_blocks: int,
        cooldown_blocks: int,
    ) -> BacktestMetrics:
        pnls = [trade.net_pnl_jpy for trade in trades]
        wins = [value for value in pnls if value > ZERO]
        losses = [value for value in pnls if value < ZERO]
        gross_profit = sum(wins, ZERO)
        gross_loss = abs(sum(losses, ZERO))
        peak = initial
        max_dd = ZERO
        for equity in equity_curve:
            peak = max(peak, equity)
            if peak > ZERO:
                max_dd = max(max_dd, (peak - equity) / peak * HUNDRED)
        consecutive = current_consecutive = 0
        for pnl in pnls:
            if pnl < ZERO:
                current_consecutive += 1
                consecutive = max(consecutive, current_consecutive)
            else:
                current_consecutive = 0
        return BacktestMetrics(
            initial_capital_jpy=initial,
            ending_equity_jpy=ending,
            total_return_pct=(ending - initial) / initial * HUNDRED,
            buy_and_hold_return_pct=buy_hold_return,
            max_drawdown_pct=max_dd,
            total_trades=len(trades),
            winning_trades=len(wins),
            losing_trades=len(losses),
            win_rate_pct=Decimal(len(wins)) / Decimal(len(trades)) * HUNDRED if trades else ZERO,
            profit_factor=gross_profit / gross_loss if gross_loss > ZERO else (
                None if gross_profit == ZERO else None
            ),
            expectancy_per_trade_jpy=sum(pnls, ZERO) / Decimal(len(pnls)) if pnls else ZERO,
            average_win_jpy=sum(wins, ZERO) / Decimal(len(wins)) if wins else ZERO,
            average_loss_jpy=sum(losses, ZERO) / Decimal(len(losses)) if losses else ZERO,
            total_fees_jpy=total_fees,
            estimated_execution_costs_jpy=execution_costs,
            exposure_time_pct=Decimal(bars_in_market) / Decimal(max(1, total_bars)) * HUNDRED,
            max_consecutive_losses=consecutive,
            best_trade_jpy=max(pnls) if pnls else ZERO,
            worst_trade_jpy=min(pnls) if pnls else ZERO,
            daily_loss_limit_blocks=daily_blocks,
            cooldown_blocks=cooldown_blocks,
        )

    def _simulate(
        self,
        candles: Sequence[AnalysisCandle],
        setups: dict[int, _Setup],
        *,
        initial_capital: Decimal,
        fee_bps: Decimal,
        slippage_bps: Decimal,
        spread_bps: Decimal,
        quantity_step: Decimal,
        max_holding_bars: int,
        scenario: _Scenario,
        trade_start_timestamp_ms: int | None = None,
    ) -> tuple[BacktestMetrics, list[BacktestTrade]]:
        fee = fee_bps * scenario.fee_multiplier
        slippage = slippage_bps * scenario.slippage_multiplier
        spread = spread_bps * scenario.spread_multiplier
        entry_side_bps = slippage + spread / Decimal("2")
        exit_side_bps = entry_side_bps
        round_trip_bps = fee * Decimal("2") + entry_side_bps + exit_side_bps

        cash = initial_capital
        position: _Position | None = None
        trades: list[BacktestTrade] = []
        equity_curve: list[Decimal] = []
        total_fees = ZERO
        execution_costs = ZERO
        bars_in_market = 0
        daily_blocks = cooldown_blocks = 0
        current_day = None
        day_start_equity = initial_capital
        trades_today = 0
        consecutive_losses = 0
        last_loss_at_ms: int | None = None
        day_locked = False

        def close_position(index: int, raw_exit: Decimal, reason: str, gap_penalty: Decimal = ZERO) -> None:
            nonlocal cash, position, total_fees, execution_costs, consecutive_losses, last_loss_at_ms
            if position is None:
                return
            applied_exit_bps = exit_side_bps + gap_penalty
            exit_fill = raw_exit * (ONE - applied_exit_bps / TEN_THOUSAND)
            exit_notional = position.quantity * exit_fill
            exit_fee = exit_notional * fee / TEN_THOUSAND
            exit_inflow = exit_notional - exit_fee
            cash += exit_inflow
            gross_pnl = (raw_exit - position.entry_reference) * position.quantity
            total_trade_costs = (
                position.entry_fee + exit_fee + position.entry_execution_cost
                + abs(raw_exit - exit_fill) * position.quantity
            )
            net_pnl = exit_inflow - position.entry_cash_outflow
            total_fees += position.entry_fee + exit_fee
            execution_costs += position.entry_execution_cost + abs(raw_exit - exit_fill) * position.quantity
            entry_base = position.entry_cash_outflow
            trades.append(BacktestTrade(
                entry_signal_timestamp_ms=candles[position.setup.signal_index].timestamp,
                entry_timestamp_ms=candles[position.entry_index].timestamp,
                exit_timestamp_ms=candles[index].timestamp + INTERVAL_MS["1min"],
                entry_reference_price=position.entry_reference,
                entry_fill_price=position.entry_fill,
                exit_reference_price=raw_exit,
                exit_fill_price=exit_fill,
                quantity=position.quantity,
                gross_pnl_jpy=gross_pnl,
                total_costs_jpy=total_trade_costs,
                net_pnl_jpy=net_pnl,
                net_return_pct=net_pnl / entry_base * HUNDRED if entry_base > ZERO else ZERO,
                exit_reason=reason,
                holding_bars=position.holding_bars,
            ))
            if net_pnl < ZERO:
                consecutive_losses += 1
                last_loss_at_ms = candles[index].timestamp + INTERVAL_MS["1min"]
            else:
                consecutive_losses = 0
            position = None

        for index, candle in enumerate(candles):
            bar_time = candle.timestamp + INTERVAL_MS["1min"]
            day = datetime.fromtimestamp(bar_time / 1000, tz=ZoneInfo("Asia/Tokyo")).date()
            if day != current_day:
                current_day = day
                day_start_equity = cash + (
                    position.quantity * candle.open if position is not None else ZERO
                )
                trades_today = 0
                # A losing streak persists across midnight until a winning trade resets it.
                day_locked = False
            exited_this_bar = False

            if position is not None:
                position.holding_bars += 1
                bars_in_market += 1
                stop_hit = candle.low <= position.setup.stop_price
                target_hit = candle.high >= position.setup.target_price
                if candle.open <= position.setup.stop_price:
                    close_position(index, candle.open, "stop_loss", scenario.stop_gap_penalty_bps)
                    exited_this_bar = True
                elif candle.open >= position.setup.target_price:
                    close_position(index, position.setup.target_price, "take_profit")
                    exited_this_bar = True
                elif stop_hit:
                    close_position(index, position.setup.stop_price, "stop_loss")
                    exited_this_bar = True
                elif target_hit:
                    close_position(index, position.setup.target_price, "take_profit")
                    exited_this_bar = True
                elif position.holding_bars >= max_holding_bars:
                    close_position(index, candle.close, "time_exit")
                    exited_this_bar = True

            if position is None and not exited_this_bar and index > 0:
                setup = setups.get(index - 1)
                signal_close_timestamp = candles[index - 1].timestamp + INTERVAL_MS['1min']
                if trade_start_timestamp_ms is not None and signal_close_timestamp < trade_start_timestamp_ms:
                    setup = None
                if setup is not None:
                    equity_before = cash
                    daily_pnl = equity_before - day_start_equity
                    if daily_pnl <= -(day_start_equity * self.maximum_daily_loss_pct / HUNDRED):
                        day_locked = True
                    if day_locked:
                        daily_blocks += 1
                    elif trades_today >= self.maximum_trades_per_day:
                        daily_blocks += 1
                    elif consecutive_losses >= self.maximum_consecutive_losses:
                        daily_blocks += 1
                    elif last_loss_at_ms is not None and 0 <= bar_time - last_loss_at_ms < self.loss_cooldown_seconds * 1000:
                        cooldown_blocks += 1
                    else:
                        entry_reference = candle.open
                        if entry_reference > setup.stop_price and entry_reference < setup.target_price:
                            entry_fill = entry_reference * (ONE + entry_side_bps / TEN_THOUSAND)
                            entry_fee = entry_fill * fee / TEN_THOUSAND
                            risk_budget = equity_before * self.risk_per_trade_pct / HUNDRED
                            stop_distance = entry_reference - setup.stop_price
                            risk_per_unit = stop_distance + entry_reference * round_trip_bps / TEN_THOUSAND
                            risk_quantity = risk_budget / risk_per_unit if risk_per_unit > ZERO else ZERO
                            max_position_value = equity_before * self.maximum_position_pct / HUNDRED
                            cash_quantity = cash / (entry_fill * (ONE + fee / TEN_THOUSAND))
                            position_quantity = min(
                                risk_quantity, max_position_value / entry_fill, cash_quantity
                            )
                            quantity = self._floor_step(position_quantity, quantity_step)
                            entry_notional = quantity * entry_fill
                            entry_fee = entry_notional * fee / TEN_THOUSAND
                            entry_cash_outflow = entry_notional + entry_fee
                            if quantity >= quantity_step and entry_cash_outflow <= cash:
                                entry_exec_cost = abs(entry_fill - entry_reference) * quantity
                                cash -= entry_cash_outflow
                                position = _Position(
                                    setup=setup, entry_index=index,
                                    entry_reference=entry_reference, entry_fill=entry_fill,
                                    quantity=quantity, entry_fee=entry_fee,
                                    entry_execution_cost=entry_exec_cost,
                                    entry_cash_outflow=entry_cash_outflow,
                                )
                                total_fees += entry_fee
                                execution_costs += entry_exec_cost
                                trades_today += 1
                                # Entry occurs at this candle's open, so this candle's high/low
                                # can legitimately trigger the stop or target after the fill.
                                bars_in_market += 1
                                position.holding_bars += 1
                                stop_hit = candle.low <= setup.stop_price
                                target_hit = candle.high >= setup.target_price
                                if candle.open <= setup.stop_price:
                                    close_position(index, candle.open, "stop_loss", scenario.stop_gap_penalty_bps)
                                    exited_this_bar = True
                                elif stop_hit:
                                    close_position(index, setup.stop_price, "stop_loss")
                                    exited_this_bar = True
                                elif candle.open >= setup.target_price or target_hit:
                                    close_position(index, setup.target_price, "take_profit")
                                    exited_this_bar = True

            equity = cash + (position.quantity * candle.close if position is not None else ZERO)
            equity_curve.append(equity)
            if equity - day_start_equity <= -(day_start_equity * self.maximum_daily_loss_pct / HUNDRED):
                day_locked = True

        if position is not None:
            close_position(len(candles) - 1, candles[-1].close, "end_of_data")
            equity_curve[-1] = cash

        ending = cash
        benchmark_candles = (
            [item for item in candles if item.timestamp >= trade_start_timestamp_ms]
            if trade_start_timestamp_ms is not None else candles
        )
        buy_hold_return = self._buy_and_hold_return(
            benchmark_candles, initial_capital, fee, entry_side_bps, exit_side_bps
        )
        metrics = self._metrics(
            initial_capital, ending, trades, equity_curve, bars_in_market,
            len(candles), total_fees, execution_costs, buy_hold_return,
            daily_blocks, cooldown_blocks,
        )
        return metrics, trades

    @staticmethod
    def _buy_and_hold_return(
        candles: Sequence[AnalysisCandle],
        initial_capital: Decimal,
        fee_bps: Decimal,
        entry_side_bps: Decimal,
        exit_side_bps: Decimal,
    ) -> Decimal:
        if len(candles) < 2:
            return ZERO
        entry_reference = candles[0].open
        exit_reference = candles[-1].close
        entry_fill = entry_reference * (ONE + entry_side_bps / TEN_THOUSAND)
        exit_fill = exit_reference * (ONE - exit_side_bps / TEN_THOUSAND)
        quantity = initial_capital / (entry_fill * (ONE + fee_bps / TEN_THOUSAND))
        exit_value = quantity * exit_fill * (ONE - fee_bps / TEN_THOUSAND)
        return (exit_value - initial_capital) / initial_capital * HUNDRED

    def run(
        self,
        pair: str,
        strategy: StrategyName,
        frames: dict[str, Sequence[AnalysisCandle]],
        *,
        initial_capital_jpy: Decimal = Decimal("100000"),
        taker_fee_bps_per_side: Decimal = Decimal("12"),
        slippage_bps_per_side: Decimal = Decimal("5"),
        spread_cost_buffer_bps: Decimal = Decimal("10"),
        quantity_step: Decimal = Decimal("0.00000001"),
        max_holding_bars: int = 30,
        fee_source: str = "configured_assumption",
        trade_start_timestamp_ms: int | None = None,
        include_stress_scenarios: bool = True,
        now_ms: int | None = None,
    ) -> BacktestResponse:
        if initial_capital_jpy <= ZERO or taker_fee_bps_per_side < ZERO:
            raise ValueError("Initial capital must be positive and taker fees cannot be negative.")
        if slippage_bps_per_side < ZERO or spread_cost_buffer_bps < ZERO or quantity_step <= ZERO:
            raise ValueError("Slippage, spread and quantity-step values are invalid.")
        if not 1 <= max_holding_bars <= 1440:
            raise ValueError("Maximum holding bars must be between 1 and 1440.")
        self._validate_frames(pair, frames)
        setups = self._signal_setups(strategy, frames)
        candles = list(frames["1min"])
        base = _Scenario("base")
        metrics, trades = self._simulate(
            candles, setups, initial_capital=initial_capital_jpy,
            fee_bps=taker_fee_bps_per_side, slippage_bps=slippage_bps_per_side,
            spread_bps=spread_cost_buffer_bps, quantity_step=quantity_step,
            max_holding_bars=max_holding_bars, scenario=base,
            trade_start_timestamp_ms=trade_start_timestamp_ms,
        )
        stress_scenarios = []
        variants = (
            _Scenario("fees_2x", fee_multiplier=Decimal("2")),
            _Scenario("slippage_2x", slippage_multiplier=Decimal("2")),
            _Scenario("spread_3x", spread_multiplier=Decimal("3")),
            _Scenario("flash_crash_stop_gap", fee_multiplier=Decimal("2"),
                      slippage_multiplier=Decimal("2"), spread_multiplier=Decimal("3"),
                      stop_gap_penalty_bps=Decimal("150")),
        )
        for variant in variants if include_stress_scenarios else ():
            stress_metrics, _ = self._simulate(
                candles, setups, initial_capital=initial_capital_jpy,
                fee_bps=taker_fee_bps_per_side, slippage_bps=slippage_bps_per_side,
                spread_bps=spread_cost_buffer_bps, quantity_step=quantity_step,
                max_holding_bars=max_holding_bars, scenario=variant,
                trade_start_timestamp_ms=trade_start_timestamp_ms,
            )
            stress_scenarios.append(StressScenarioResult(
                scenario=variant.name, total_return_pct=stress_metrics.total_return_pct,
                max_drawdown_pct=stress_metrics.max_drawdown_pct,
                total_trades=stress_metrics.total_trades,
                total_fees_jpy=stress_metrics.total_fees_jpy,
                estimated_execution_costs_jpy=stress_metrics.estimated_execution_costs_jpy,
                ending_equity_jpy=stress_metrics.ending_equity_jpy,
            ))
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        return BacktestResponse(
            pair=pair.lower(), strategy=strategy, generated_at_ms=now,
            first_candle_timestamp_ms=candles[0].timestamp,
            last_candle_timestamp_ms=candles[-1].timestamp,
            candle_count_1m=len(candles), candle_count_5m=len(frames["5min"]),
            candle_count_15m=len(frames["15min"]),
            fee_source=fee_source, metrics=metrics,
            stress_scenarios=stress_scenarios, trades=trades[-500:],
        )
