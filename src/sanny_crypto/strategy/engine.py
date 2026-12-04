"""Multi-timeframe, cost-aware short-term spot setup research."""
from decimal import Decimal
from typing import Sequence

from sanny_crypto.analysis.engine import TechnicalIndicatorEngine
from sanny_crypto.analysis.models import AnalysisCandle, IndicatorPoint
from sanny_crypto.intelligence.engine import MarketIntelligenceEngine
from sanny_crypto.intelligence.models import MarketIntelligenceResponse
from sanny_crypto.strategy.models import (
    NewsGuardSummary,
    StrategyCandidate,
    StrategyResearchResponse,
    TimeframeSummary,
)

ZERO = Decimal("0")
ONE = Decimal("1")
TEN_THOUSAND = Decimal("10000")
INTERVAL_MS = {"1min": 60_000, "5min": 300_000, "15min": 900_000}


class StrategyResearchEngine:
    def __init__(
        self,
        *,
        assumed_taker_fee_bps_per_side: Decimal = Decimal("12"),
        slippage_buffer_bps_per_side: Decimal = Decimal("5"),
        spread_cost_buffer_bps: Decimal = Decimal("10"),
        minimum_net_target_headroom_bps: Decimal = Decimal("10"),
        minimum_reward_risk_ratio: Decimal = Decimal("1.4"),
        stop_atr_multiple: Decimal = Decimal("1.0"),
        target_atr_multiple: Decimal = Decimal("1.5"),
    ) -> None:
        if assumed_taker_fee_bps_per_side < ZERO or slippage_buffer_bps_per_side < ZERO:
            raise ValueError("Fee and slippage assumptions cannot be negative.")
        if spread_cost_buffer_bps < ZERO or minimum_net_target_headroom_bps < ZERO:
            raise ValueError("Spread and net-headroom thresholds cannot be negative.")
        if minimum_reward_risk_ratio <= ZERO or stop_atr_multiple <= ZERO or target_atr_multiple <= ZERO:
            raise ValueError("Risk/reward and ATR multiples must be positive.")
        self.assumed_taker_fee_bps_per_side = assumed_taker_fee_bps_per_side
        self.slippage_buffer_bps_per_side = slippage_buffer_bps_per_side
        self.spread_cost_buffer_bps = spread_cost_buffer_bps
        self.minimum_net_target_headroom_bps = minimum_net_target_headroom_bps
        self.minimum_reward_risk_ratio = minimum_reward_risk_ratio
        self.stop_atr_multiple = stop_atr_multiple
        self.target_atr_multiple = target_atr_multiple
        self.indicator_engine = TechnicalIndicatorEngine()
        self.intelligence_engine = MarketIntelligenceEngine()

    @staticmethod
    def _frame_summary(
        interval: str,
        candles: Sequence[AnalysisCandle],
        points: Sequence[IndicatorPoint],
        intelligence: MarketIntelligenceResponse,
    ) -> TimeframeSummary:
        latest = points[-1]
        return TimeframeSummary(
            interval=interval, candle_count=len(candles),
            latest_closed_candle_timestamp_ms=candles[-1].timestamp,
            market_regime=intelligence.market_regime,
            volatility_regime=intelligence.volatility_regime,
            adx_14=intelligence.adx_14,
            momentum_label=intelligence.momentum_label,
            volume_ratio=intelligence.volume_ratio,
            breakout_status=intelligence.breakout.status,
            ema_9=latest.ema_9, ema_21=latest.ema_21,
            rsi_14=latest.rsi_14, macd_histogram=latest.macd_histogram,
            atr_14=latest.atr_14,
        )

    def _candidate(
        self,
        *,
        strategy: str,
        reasons: list[str],
        entry: Decimal | None,
        atr: Decimal | None,
        fee_bps: Decimal,
        fee_source: str,
        news_guard: NewsGuardSummary,
        candle_is_closed: bool,
    ) -> StrategyCandidate:
        round_trip_cost = fee_bps * Decimal("2") + self.slippage_buffer_bps_per_side * Decimal("2") + self.spread_cost_buffer_bps
        missing_checks = [
            "live_order_book_execution_cost_not_rechecked",
            "portfolio_risk_limits_not_applied",
            "paper_forward_validation_not_completed",
        ]
        if news_guard.state != "clear":
            missing_checks.append("current_news_guard_not_clear")
        if not candle_is_closed:
            reasons.append("latest_1min_candle_not_confirmed_closed")
        if entry is None or atr is None or atr <= ZERO or entry <= ZERO:
            return StrategyCandidate(
                strategy=strategy, state="insufficient_data",
                assumed_taker_fee_bps_per_side=fee_bps,
                estimated_slippage_buffer_bps_per_side=self.slippage_buffer_bps_per_side,
                spread_cost_buffer_bps=self.spread_cost_buffer_bps,
                estimated_round_trip_cost_bps=round_trip_cost,
                rejection_reasons=reasons + ["entry_or_atr_unavailable"],
                missing_execution_checks=missing_checks,
                explanation="Not enough closed-candle data to calculate a cost-aware reference setup.",
            )

        stop_multiple = Decimal("1.2") if strategy == "dip_buying" else self.stop_atr_multiple
        target_multiple = Decimal("1.8") if strategy == "dip_buying" else self.target_atr_multiple
        stop = entry - atr * stop_multiple
        target = entry + atr * target_multiple
        stop_risk = (entry - stop) / entry * TEN_THOUSAND
        gross_target = (target - entry) / entry * TEN_THOUSAND
        net_headroom = gross_target - round_trip_cost
        rr_ratio = gross_target / stop_risk if stop_risk > ZERO else ZERO

        if net_headroom < self.minimum_net_target_headroom_bps:
            reasons.append("target_move_does_not_clear_round_trip_cost_hurdle")
        if rr_ratio < self.minimum_reward_risk_ratio:
            reasons.append("reward_risk_ratio_below_minimum")
        if news_guard.state == "high_impact_event":
            reasons.append("recent_high_impact_news_risk")
        state = "research_candidate" if not reasons else "rejected"
        explanation = (
            "A long-only spot setup passed the deterministic research filters. The reference target "
            "move is an ATR-based scenario, not an expected return or win-probability estimate."
            if state == "research_candidate"
            else "The setup was rejected by one or more deterministic research or risk filters."
        )
        return StrategyCandidate(
            strategy=strategy, state=state, entry_reference_price=entry,
            stop_reference_price=stop, target_reference_price=target,
            stop_risk_bps=stop_risk, gross_target_move_bps=gross_target,
            assumed_taker_fee_bps_per_side=fee_bps,
            estimated_slippage_buffer_bps_per_side=self.slippage_buffer_bps_per_side,
            spread_cost_buffer_bps=self.spread_cost_buffer_bps,
            estimated_round_trip_cost_bps=round_trip_cost,
            net_target_headroom_bps=net_headroom,
            gross_reward_risk_ratio=rr_ratio,
            rejection_reasons=reasons, missing_execution_checks=missing_checks,
            explanation=explanation,
        )

    def evaluate(
        self,
        pair: str,
        frames: dict[str, Sequence[AnalysisCandle]],
        *,
        news_guard: NewsGuardSummary,
        fee_bps_per_side: Decimal | None = None,
        fee_source: str = "configured_assumption",
        now_ms: int,
    ) -> StrategyResearchResponse:
        summaries: list[TimeframeSummary] = []
        intelligence: dict[str, MarketIntelligenceResponse] = {}
        indicators: dict[str, list[IndicatorPoint]] = {}
        context_reasons: list[str] = []
        for interval in ("1min", "5min", "15min"):
            candles = list(frames.get(interval, []))
            if len(candles) < 60:
                context_reasons.append(f"insufficient_{interval}_closed_candles")
                continue
            if candles[-1].pair != pair.lower() or candles[-1].interval != interval:
                context_reasons.append(f"invalid_{interval}_candle_frame")
                continue
            if any(candle.is_closed is not True for candle in candles[-3:]):
                context_reasons.append(f"latest_{interval}_candle_not_closed")
                continue
            latest_close_ms = candles[-1].timestamp + INTERVAL_MS[interval]
            max_age_ms = INTERVAL_MS[interval] * 3
            if latest_close_ms > now_ms or now_ms - latest_close_ms > max_age_ms:
                context_reasons.append(f"{interval}_candles_stale_or_future")
                continue
            try:
                points = self.indicator_engine.calculate(candles)
                intel = self.intelligence_engine.analyze(candles)
            except ValueError:
                context_reasons.append(f"invalid_{interval}_candle_history")
                continue
            indicators[interval] = points
            intelligence[interval] = intel
            summaries.append(self._frame_summary(interval, candles, points, intel))

        required_frames = {"1min", "5min", "15min"}
        missing_frames = required_frames - intelligence.keys()
        fee_bps = fee_bps_per_side if fee_bps_per_side is not None else self.assumed_taker_fee_bps_per_side
        if fee_bps < ZERO:
            context_reasons.append("invalid_negative_taker_fee")

        if not missing_frames:
            ends = {
                interval: frames[interval][-1].timestamp + INTERVAL_MS[interval]
                for interval in required_frames
            }
            one_minute_end = ends["1min"]
            if not (0 <= one_minute_end - ends["5min"] <= INTERVAL_MS["5min"] * 2):
                context_reasons.append("5min_context_not_time_aligned")
            if not (0 <= one_minute_end - ends["15min"] <= INTERVAL_MS["15min"] * 2):
                context_reasons.append("15min_context_not_time_aligned")

        latest_1m = list(frames.get("1min", []))[-1:] 
        entry = latest_1m[0].close if latest_1m else None
        atr = indicators["1min"][-1].atr_14 if "1min" in indicators else None
        closed = bool(latest_1m and latest_1m[0].is_closed is True)
        common_reasons = list(context_reasons)
        if news_guard.state == "high_impact_event":
            common_reasons.append("recent_high_impact_news_risk")

        if not missing_frames and not context_reasons and all(
            indicators[interval][-1].atr_14 is not None for interval in required_frames
        ):
            one = intelligence["1min"]
            five = intelligence["5min"]
            fifteen = intelligence["15min"]
            point = indicators["1min"][-1]
            reasons_trend: list[str] = []
            if five.market_regime != "bullish":
                reasons_trend.append("5min_trend_not_bullish")
            if fifteen.market_regime != "bullish":
                reasons_trend.append("15min_trend_not_bullish")
            if point.ema_9 is None or point.ema_21 is None or point.ema_9 <= point.ema_21:
                reasons_trend.append("1min_ema_alignment_not_bullish")
            if entry is None or point.ema_21 is None or entry <= point.ema_21:
                reasons_trend.append("1min_close_not_above_ema21")
            if point.rsi_14 is None or not Decimal("45") <= point.rsi_14 <= Decimal("70"):
                reasons_trend.append("1min_rsi_outside_pullback_recovery_band")
            if point.macd_histogram is None or point.macd_histogram <= ZERO:
                reasons_trend.append("1min_macd_momentum_not_positive")
            if one.volatility_regime == "high" or five.volatility_regime == "high":
                reasons_trend.append("high_volatility_regime")
            if one.volume_ratio is None or one.volume_ratio < Decimal("0.8"):
                reasons_trend.append("1min_volume_confirmation_unavailable_or_weak")
            if news_guard.state != "clear":
                reasons_trend.append("news_guard_not_clear")

            reasons_breakout: list[str] = []
            if one.breakout.status != "bullish_confirmed":
                reasons_breakout.append("1min_bullish_breakout_not_confirmed")
            if five.market_regime != "bullish":
                reasons_breakout.append("5min_trend_not_bullish")
            if fifteen.market_regime != "bullish":
                reasons_breakout.append("15min_trend_not_bullish")
            if one.volatility_regime == "high" or five.volatility_regime == "high":
                reasons_breakout.append("high_volatility_regime")
            if news_guard.state != "clear":
                reasons_breakout.append("news_guard_not_clear")
        else:
            reasons_trend = list(common_reasons)
            reasons_breakout = list(common_reasons)

        candidates = [
            self._candidate(
                strategy="trend_pullback", reasons=reasons_trend, entry=entry, atr=atr,
                fee_bps=fee_bps, fee_source=fee_source, news_guard=news_guard,
                candle_is_closed=closed,
            ),
            self._candidate(
                strategy="confirmed_breakout", reasons=reasons_breakout, entry=entry, atr=atr,
                fee_bps=fee_bps, fee_source=fee_source, news_guard=news_guard,
                candle_is_closed=closed,
            ),
        ]

        # Range mean reversion and dip buying are evaluated independently of the
        # bullish-only trend families. These remain research hypotheses, not orders.
        if not missing_frames and not context_reasons:
            candles_1m = list(frames["1min"])
            points_1m = indicators["1min"]
            latest_candle = candles_1m[-1]
            previous_candle = candles_1m[-2]
            latest_point = points_1m[-1]
            previous_point = points_1m[-2]
            one = intelligence["1min"]
            five = intelligence["5min"]
            fifteen = intelligence["15min"]
            higher_regimes = {five.market_regime, fifteen.market_regime}
            high_volatility = any(
                item.volatility_regime == "high" for item in (one, five, fifteen)
            )
            recent_lower_touch = any(
                points_1m[offset].bollinger_lower is not None
                and candles_1m[offset].low <= points_1m[offset].bollinger_lower
                for offset in range(max(0, len(candles_1m) - 3), len(candles_1m))
            )

            mean_reversion_reasons: list[str] = []
            if not (
                higher_regimes <= {"sideways", "transitional"}
                and "sideways" in higher_regimes
            ):
                mean_reversion_reasons.append("higher_timeframes_not_in_range_regime")
            if high_volatility:
                mean_reversion_reasons.append("high_volatility_regime")
            if (
                latest_point.rsi_14 is None
                or previous_point.rsi_14 is None
                or not Decimal("25") <= latest_point.rsi_14 <= Decimal("45")
                or latest_point.rsi_14 <= previous_point.rsi_14
            ):
                mean_reversion_reasons.append("oversold_rsi_not_recovering_inside_range")
            if (
                latest_point.bollinger_lower is None
                or latest_candle.close <= latest_point.bollinger_lower
                or not recent_lower_touch
            ):
                mean_reversion_reasons.append("lower_bollinger_rejection_not_confirmed")
            if latest_candle.close <= latest_candle.open:
                mean_reversion_reasons.append("positive_reversal_candle_not_confirmed")
            if one.volume_ratio is None or one.volume_ratio < Decimal("0.8"):
                mean_reversion_reasons.append("reversal_volume_confirmation_weak")
            if news_guard.state != "clear":
                mean_reversion_reasons.append("news_guard_not_clear")

            dip_buying_reasons: list[str] = []
            min_rsi = Decimal("30") if high_volatility else Decimal("20")
            max_rsi = Decimal("32") if high_volatility else Decimal("40")
            min_volume = Decimal("1.5") if high_volatility else Decimal("1.0")
            if not recent_lower_touch:
                dip_buying_reasons.append("recent_lower_bollinger_excursion_missing")
            if (
                latest_point.rsi_14 is None
                or previous_point.rsi_14 is None
                or not min_rsi <= latest_point.rsi_14 <= max_rsi
                or latest_point.rsi_14 <= previous_point.rsi_14
            ):
                dip_buying_reasons.append("oversold_rsi_rebound_not_confirmed")
            if (
                latest_point.ema_9 is None
                or latest_candle.close <= latest_point.ema_9
                or latest_candle.close <= previous_candle.high
                or latest_candle.close <= latest_candle.open
            ):
                dip_buying_reasons.append("short_term_price_reclaim_not_confirmed")
            if one.volume_ratio is None or one.volume_ratio < min_volume:
                dip_buying_reasons.append("dip_buy_volume_confirmation_weak")
            if news_guard.state != "clear":
                dip_buying_reasons.append("news_guard_not_clear")

        else:
            mean_reversion_reasons = list(common_reasons)
            dip_buying_reasons = list(common_reasons)

        candidates.extend([
            self._candidate(
                strategy="mean_reversion", reasons=mean_reversion_reasons, entry=entry, atr=atr,
                fee_bps=fee_bps, fee_source=fee_source, news_guard=news_guard,
                candle_is_closed=closed,
            ),
            self._candidate(
                strategy="dip_buying", reasons=dip_buying_reasons, entry=entry, atr=atr,
                fee_bps=fee_bps, fee_source=fee_source, news_guard=news_guard,
                candle_is_closed=closed,
            ),
        ])
        return StrategyResearchResponse(
            pair=pair.lower(), generated_at_ms=now_ms, timeframes=summaries,
            news_guard=news_guard, fee_source=fee_source, candidates=candidates,
        )
