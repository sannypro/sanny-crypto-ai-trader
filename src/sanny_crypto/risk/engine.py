"""Fail-closed position sizing, exposure limits and paper-entry risk gates."""
from decimal import Decimal, ROUND_DOWN
import time

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus
from sanny_crypto.risk.models import RiskEvaluationRequest, RiskEvaluationResponse

ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")
TEN_THOUSAND = Decimal("10000")


class PortfolioRiskEngine:
    def __init__(
        self,
        *,
        risk_per_trade_pct: Decimal = Decimal("0.5"),
        maximum_daily_loss_pct: Decimal = Decimal("2.0"),
        maximum_position_pct: Decimal = Decimal("20"),
        maximum_portfolio_exposure_pct: Decimal = Decimal("50"),
        maximum_open_positions: int = 3,
        maximum_trades_per_day: int = 8,
        maximum_consecutive_losses: int = 3,
        loss_cooldown_seconds: int = 1800,
        minimum_order_notional_jpy: Decimal = Decimal("1000"),
        minimum_reward_risk_ratio: Decimal = Decimal("1.4"),
        assumed_taker_fee_bps_per_side: Decimal = Decimal("12"),
        kill_switch_enabled: bool = False,
    ) -> None:
        if not ZERO < risk_per_trade_pct <= maximum_daily_loss_pct <= Decimal("10"):
            raise ValueError("Risk-per-trade and daily-loss thresholds must be positive and ordered.")
        if not ZERO < maximum_position_pct <= maximum_portfolio_exposure_pct <= ONE_HUNDRED:
            raise ValueError("Position/exposure percentages must be positive and <= 100.")
        if min(maximum_open_positions, maximum_trades_per_day, maximum_consecutive_losses) < 1:
            raise ValueError("Position, trade and loss-count limits must be at least one.")
        if loss_cooldown_seconds < 0 or minimum_order_notional_jpy <= ZERO:
            raise ValueError("Cooldown and minimum order notional are invalid.")
        if minimum_reward_risk_ratio <= ZERO or assumed_taker_fee_bps_per_side < ZERO:
            raise ValueError("Reward/risk and fee assumptions are invalid.")
        self.risk_per_trade_pct = risk_per_trade_pct
        self.maximum_daily_loss_pct = maximum_daily_loss_pct
        self.maximum_position_pct = maximum_position_pct
        self.maximum_portfolio_exposure_pct = maximum_portfolio_exposure_pct
        self.maximum_open_positions = maximum_open_positions
        self.maximum_trades_per_day = maximum_trades_per_day
        self.maximum_consecutive_losses = maximum_consecutive_losses
        self.loss_cooldown_seconds = loss_cooldown_seconds
        self.minimum_order_notional_jpy = minimum_order_notional_jpy
        self.minimum_reward_risk_ratio = minimum_reward_risk_ratio
        self.assumed_taker_fee_bps_per_side = assumed_taker_fee_bps_per_side
        self.kill_switch_enabled = kill_switch_enabled

    @staticmethod
    def _floor_to_step(quantity: Decimal, step: Decimal) -> Decimal:
        if step <= ZERO:
            raise ValueError("Quantity step must be positive.")
        return (quantity / step).to_integral_value(rounding=ROUND_DOWN) * step

    def evaluate(
        self,
        request: RiskEvaluationRequest,
        *,
        pair_info: BitbankPairInfo | None,
        pair_status: BitbankPairStatus | None,
        now_ms: int | None = None,
    ) -> RiskEvaluationResponse:
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        portfolio = request.portfolio
        reasons: list[str] = []
        normalized_pair = request.pair.strip().lower()
        if normalized_pair in {item.strip().lower() for item in portfolio.open_position_pairs}:
            reasons.append("position_already_open_for_pair")
        if self.kill_switch_enabled:
            reasons.append("emergency_kill_switch_enabled")
        if not request.strategy_candidate_approved:
            reasons.append("strategy_candidate_not_approved")
        if not request.market_data_fresh:
            reasons.append("market_data_not_fresh")
        if not request.news_guard_clear:
            reasons.append("news_guard_not_clear")
        if request.order_book_state != "ready":
            reasons.append(f"order_book_{request.order_book_state}")
        if request.stop_price >= request.entry_price:
            reasons.append("spot_stop_must_be_below_entry_price")
        if request.target_price is not None and request.target_price <= request.entry_price:
            reasons.append("long_spot_target_must_be_above_entry_price")
        if pair_info is None:
            reasons.append("pair_metadata_unavailable")
        else:
            if not pair_info.is_enabled:
                reasons.append("pair_disabled")
            if pair_info.stop_order or pair_info.stop_order_and_cancel:
                reasons.append("pair_orders_suspended")
            if pair_info.stop_buy_order:
                reasons.append("pair_buy_orders_suspended")
            if pair_info.stop_sell_order:
                reasons.append("pair_sell_orders_suspended")
        if pair_status is None:
            reasons.append("pair_exchange_status_unavailable")
        elif pair_status.status != "NORMAL":
            reasons.append(f"pair_exchange_status_{pair_status.status.lower()}")

        daily_loss_limit = portfolio.day_start_equity_jpy * self.maximum_daily_loss_pct / ONE_HUNDRED
        daily_loss_used = max(ZERO, -portfolio.daily_pnl_jpy)
        daily_loss_remaining = max(ZERO, daily_loss_limit - daily_loss_used)
        daily_loss_pct = daily_loss_used / portfolio.day_start_equity_jpy * ONE_HUNDRED
        if daily_loss_pct >= self.maximum_daily_loss_pct:
            reasons.append("daily_loss_limit_reached")
        if portfolio.trades_today >= self.maximum_trades_per_day:
            reasons.append("maximum_daily_trade_count_reached")
        if portfolio.active_positions_count >= self.maximum_open_positions:
            reasons.append("maximum_open_positions_reached")
        if portfolio.consecutive_losses >= self.maximum_consecutive_losses:
            reasons.append("maximum_consecutive_losses_reached")
        if portfolio.last_loss_at_ms is not None:
            loss_age_ms = now - portfolio.last_loss_at_ms
            if 0 <= loss_age_ms < self.loss_cooldown_seconds * 1000:
                reasons.append("post_loss_cooldown_active")
            elif loss_age_ms < 0:
                reasons.append("last_loss_timestamp_in_future")

        fee_bps = self.assumed_taker_fee_bps_per_side
        if pair_info is not None and pair_info.taker_fee_rate_quote is not None:
            fee_bps = pair_info.taker_fee_rate_quote * TEN_THOUSAND
        round_trip_cost_bps = (
            fee_bps * Decimal("2")
            + request.estimated_slippage_bps_per_side * Decimal("2")
            + request.spread_cost_buffer_bps
        )

        risk_budget = portfolio.equity_jpy * self.risk_per_trade_pct / ONE_HUNDRED
        risk_budget = min(risk_budget, daily_loss_remaining)
        max_position_notional = portfolio.equity_jpy * self.maximum_position_pct / ONE_HUNDRED
        portfolio_exposure_cap = portfolio.equity_jpy * self.maximum_portfolio_exposure_pct / ONE_HUNDRED
        exposure_remaining = max(ZERO, portfolio_exposure_cap - portfolio.current_open_exposure_jpy)
        maximum_notional = min(max_position_notional, portfolio.available_cash_jpy, exposure_remaining)

        stop_distance = max(ZERO, request.entry_price - request.stop_price)
        cost_per_unit = request.entry_price * round_trip_cost_bps / TEN_THOUSAND
        loss_per_unit = stop_distance + cost_per_unit
        raw_quantity = risk_budget / loss_per_unit if loss_per_unit > ZERO else ZERO
        raw_quantity = min(raw_quantity, maximum_notional / request.entry_price)
        min_amount = pair_info.unit_amount if pair_info is not None else ZERO
        if pair_status is not None:
            min_amount = max(min_amount, pair_status.min_amount)
        quantity_step = max(pair_info.unit_amount, Decimal("0.00000001")) if pair_info else Decimal("0.00000001")
        quantity = self._floor_to_step(raw_quantity, quantity_step)
        notional = quantity * request.entry_price
        estimated_cost = notional * round_trip_cost_bps / TEN_THOUSAND
        estimated_stop_loss = quantity * stop_distance + estimated_cost
        risk_pct = estimated_stop_loss / portfolio.equity_jpy * ONE_HUNDRED

        rr_ratio: Decimal | None = None
        if request.target_price is not None and stop_distance > ZERO:
            rr_ratio = (request.target_price - request.entry_price) / stop_distance
            if rr_ratio < self.minimum_reward_risk_ratio:
                reasons.append("reward_risk_ratio_below_minimum")
        if quantity < min_amount:
            reasons.append("calculated_quantity_below_exchange_minimum")
        if notional < self.minimum_order_notional_jpy:
            reasons.append("calculated_notional_below_configured_minimum")
        if notional <= ZERO or maximum_notional <= ZERO:
            reasons.append("no_available_position_capacity")
        if not reasons and estimated_stop_loss > risk_budget:
            reasons.append("calculated_stop_loss_exceeds_risk_budget")

        return RiskEvaluationResponse(
            pair=normalized_pair, state="approved" if not reasons else "blocked",
            evaluation_timestamp_ms=now, kill_switch_enabled=self.kill_switch_enabled,
            pair_exchange_status=pair_status.status if pair_status is not None else None,
            taker_fee_bps_per_side=fee_bps,
            estimated_round_trip_cost_bps=round_trip_cost_bps,
            risk_budget_jpy=risk_budget,
            daily_loss_remaining_jpy=daily_loss_remaining,
            maximum_position_notional_jpy=maximum_notional,
            approved_quantity=quantity if not reasons else ZERO,
            approved_notional_jpy=notional if not reasons else ZERO,
            estimated_stop_loss_including_costs_jpy=estimated_stop_loss,
            estimated_total_cost_jpy=estimated_cost,
            estimated_risk_pct_of_equity=risk_pct,
            gross_reward_risk_ratio=rr_ratio,
            rejection_reasons=sorted(set(reasons)),
        )
