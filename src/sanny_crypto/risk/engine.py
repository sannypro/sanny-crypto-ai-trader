"""Fail-closed portfolio risk engine for hypothetical long-only spot sizing."""
from decimal import Decimal, ROUND_DOWN
import time

from sanny_crypto.risk.models import (
    PaperPortfolioSnapshot,
    RiskCandidate,
    RiskEvaluationResponse,
    RiskLimits,
)

ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


class PortfolioRiskEngine:
    def __init__(
        self,
        *,
        max_daily_loss_pct: Decimal = Decimal("2.0"),
        risk_per_trade_pct: Decimal = Decimal("0.5"),
        max_open_risk_pct: Decimal = Decimal("1.5"),
        max_position_pct: Decimal = Decimal("20"),
        max_total_exposure_pct: Decimal = Decimal("60"),
        cash_reserve_pct: Decimal = Decimal("20"),
        max_open_positions: int = 3,
        max_trades_per_day: int = 8,
        max_consecutive_losses: int = 3,
        loss_cooldown_minutes: int = 30,
    ) -> None:
        if not ZERO < risk_per_trade_pct <= max_open_risk_pct <= max_daily_loss_pct:
            raise ValueError("Risk percentages must satisfy 0 < per-trade <= open-risk <= daily-loss.")
        if not ZERO < max_position_pct <= max_total_exposure_pct <= ONE_HUNDRED:
            raise ValueError("Exposure percentages must satisfy 0 < position <= total <= 100.")
        if not ZERO <= cash_reserve_pct < ONE_HUNDRED:
            raise ValueError("Cash reserve percentage must be in [0, 100).")
        if min(max_open_positions, max_trades_per_day, max_consecutive_losses) < 1:
            raise ValueError("Count limits must be positive.")
        if loss_cooldown_minutes < 0:
            raise ValueError("Loss cooldown cannot be negative.")
        self.max_daily_loss_pct = max_daily_loss_pct
        self.risk_per_trade_pct = risk_per_trade_pct
        self.max_open_risk_pct = max_open_risk_pct
        self.max_position_pct = max_position_pct
        self.max_total_exposure_pct = max_total_exposure_pct
        self.cash_reserve_pct = cash_reserve_pct
        self.max_open_positions = max_open_positions
        self.max_trades_per_day = max_trades_per_day
        self.max_consecutive_losses = max_consecutive_losses
        self.loss_cooldown_minutes = loss_cooldown_minutes

    def _limits(self) -> RiskLimits:
        return RiskLimits(
            max_daily_loss_pct=self.max_daily_loss_pct,
            risk_per_trade_pct=self.risk_per_trade_pct,
            max_open_risk_pct=self.max_open_risk_pct,
            max_position_pct=self.max_position_pct,
            max_total_exposure_pct=self.max_total_exposure_pct,
            cash_reserve_pct=self.cash_reserve_pct,
            max_open_positions=self.max_open_positions,
            max_trades_per_day=self.max_trades_per_day,
            max_consecutive_losses=self.max_consecutive_losses,
            loss_cooldown_minutes=self.loss_cooldown_minutes,
        )

    def evaluate(
        self,
        portfolio: PaperPortfolioSnapshot,
        candidate: RiskCandidate,
        *,
        now_ms: int | None = None,
        paper_mode: bool = True,
    ) -> RiskEvaluationResponse:
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        reasons: list[str] = []
        equity = portfolio.equity_jpy
        daily_net_pnl = portfolio.realized_pnl_today_jpy + portfolio.unrealized_pnl_today_jpy
        daily_loss = max(ZERO, -daily_net_pnl)
        daily_loss_pct = daily_loss / equity * ONE_HUNDRED
        exposure = ZERO
        existing_risk = ZERO

        if not paper_mode:
            reasons.append("paper_mode_only_live_execution_is_disabled")
        if not candidate.research_candidate_approved:
            reasons.append("strategy_research_candidate_not_approved")
        if candidate.stop_reference_price <= ZERO or candidate.stop_reference_price >= candidate.entry_reference_price:
            reasons.append("invalid_or_missing_long_spot_stop")

        position_pairs: set[str] = set()
        position_data_valid = True
        for position in portfolio.open_positions:
            normalized_pair = position.pair.strip().lower()
            if normalized_pair in position_pairs:
                reasons.append("duplicate_open_position_pair")
            position_pairs.add(normalized_pair)
            if position.current_mark_price <= ZERO or position.average_entry_price <= ZERO:
                position_data_valid = False
                reasons.append("invalid_existing_position_mark_or_entry")
            else:
                exposure += position.quantity * position.current_mark_price
            if position.stop_loss_price is None:
                position_data_valid = False
                reasons.append("existing_position_stop_missing")
            elif position.stop_loss_price <= ZERO or position.stop_loss_price >= position.average_entry_price:
                position_data_valid = False
                reasons.append("existing_position_stop_invalid")
            else:
                existing_risk += position.quantity * (
                    position.average_entry_price - position.stop_loss_price
                )

        if not position_data_valid:
            existing_risk_result = None
        else:
            existing_risk_result = existing_risk

        if daily_loss_pct >= self.max_daily_loss_pct:
            reasons.append("daily_loss_limit_reached")
        if portfolio.trades_today >= self.max_trades_per_day:
            reasons.append("daily_trade_count_limit_reached")
        if portfolio.consecutive_losses >= self.max_consecutive_losses:
            reasons.append("consecutive_loss_limit_reached")
        if len(portfolio.open_positions) >= self.max_open_positions:
            reasons.append("maximum_open_positions_reached")
        if candidate.pair.strip().lower() in position_pairs:
            reasons.append("position_already_open_no_averaging_down")
        if portfolio.last_loss_at_ms is not None:
            if portfolio.last_loss_at_ms > now + 300_000:
                reasons.append("last_loss_timestamp_in_future")
            elif now - portfolio.last_loss_at_ms < self.loss_cooldown_minutes * 60_000:
                reasons.append("post_loss_cooldown_active")
        if portfolio.available_cash_jpy > equity * Decimal("1.05"):
            reasons.append("available_cash_exceeds_equity_snapshot")
        if not position_data_valid:
            reasons.append("portfolio_risk_snapshot_incomplete")
        if exposure > equity * self.max_total_exposure_pct / ONE_HUNDRED:
            reasons.append("existing_exposure_limit_exceeded")
        if existing_risk_result is not None and existing_risk > equity * self.max_open_risk_pct / ONE_HUNDRED:
            reasons.append("existing_open_risk_limit_exceeded")

        risk_budget = min(
            equity * self.risk_per_trade_pct / ONE_HUNDRED,
            max(ZERO, equity * self.max_open_risk_pct / ONE_HUNDRED - existing_risk),
        )
        stop_distance = candidate.entry_reference_price - candidate.stop_reference_price
        if stop_distance <= ZERO:
            risk_budget = ZERO

        if reasons:
            return RiskEvaluationResponse(
                pair=candidate.pair.strip().lower(), decision="rejected",
                reasons=sorted(set(reasons)), equity_jpy=equity,
                available_cash_jpy=portfolio.available_cash_jpy,
                daily_loss_pct=daily_loss_pct, existing_exposure_jpy=exposure,
                existing_open_risk_jpy=existing_risk_result,
                risk_budget_jpy=risk_budget, limits=self._limits(),
            )

        risk_fraction = stop_distance / candidate.entry_reference_price
        risk_limited_notional = risk_budget / risk_fraction
        position_cap = equity * self.max_position_pct / ONE_HUNDRED
        spendable_cash = portfolio.available_cash_jpy * (
            ONE_HUNDRED - self.cash_reserve_pct
        ) / ONE_HUNDRED
        remaining_exposure_cap = max(
            ZERO, equity * self.max_total_exposure_pct / ONE_HUNDRED - exposure
        )
        notional_cap = min(risk_limited_notional, position_cap, spendable_cash, remaining_exposure_cap)
        raw_quantity = notional_cap / candidate.entry_reference_price
        step_units = (raw_quantity / candidate.amount_step).to_integral_value(rounding=ROUND_DOWN)
        quantity = step_units * candidate.amount_step
        notional = quantity * candidate.entry_reference_price
        proposed_risk = quantity * stop_distance
        if quantity <= ZERO or quantity < candidate.minimum_order_amount:
            reasons.append("proposed_quantity_below_exchange_minimum")
        if notional <= ZERO:
            reasons.append("no_spendable_position_notional")
        if proposed_risk > risk_budget:
            reasons.append("rounded_quantity_exceeds_risk_budget")

        decision = "paper_approved" if not reasons else "rejected"
        return RiskEvaluationResponse(
            pair=candidate.pair.strip().lower(), decision=decision,
            reasons=reasons, equity_jpy=equity,
            available_cash_jpy=portfolio.available_cash_jpy,
            daily_loss_pct=daily_loss_pct, existing_exposure_jpy=exposure,
            existing_open_risk_jpy=existing_risk_result,
            risk_budget_jpy=risk_budget if decision == "paper_approved" else ZERO,
            proposed_quantity=quantity if decision == "paper_approved" else ZERO,
            proposed_notional_jpy=notional if decision == "paper_approved" else ZERO,
            proposed_risk_jpy=proposed_risk if decision == "paper_approved" else ZERO,
            proposed_position_pct=notional / equity * ONE_HUNDRED if decision == "paper_approved" else ZERO,
            remaining_cash_after_proposal_jpy=(
                portfolio.available_cash_jpy - notional if decision == "paper_approved"
                else portfolio.available_cash_jpy
            ),
            limits=self._limits(),
        )
