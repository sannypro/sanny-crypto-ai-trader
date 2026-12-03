from decimal import Decimal

from sanny_crypto.risk.engine import PortfolioRiskEngine
from sanny_crypto.risk.models import PaperPortfolioSnapshot, PaperPosition, RiskCandidate

NOW = 1_800_000_000_000


def portfolio(**overrides):
    values = {
        "equity_jpy": "100000", "available_cash_jpy": "100000",
        "realized_pnl_today_jpy": "0", "unrealized_pnl_today_jpy": "0",
        "open_positions": [], "trades_today": 0, "consecutive_losses": 0,
        "last_loss_at_ms": None,
    }
    values.update(overrides)
    return PaperPortfolioSnapshot.model_validate(values)


def candidate(**overrides):
    values = {
        "pair": "btc_jpy", "research_candidate_approved": True,
        "entry_reference_price": "100", "stop_reference_price": "99",
        "minimum_order_amount": "0.0001", "amount_step": "0.0001",
    }
    values.update(overrides)
    return RiskCandidate.model_validate(values)


def test_risk_sizing_caps_per_trade_risk_and_preserves_cash_reserve():
    result = PortfolioRiskEngine().evaluate(portfolio(), candidate(), now_ms=NOW)
    assert result.decision == "paper_approved"
    assert result.paper_only and not result.order_submitted
    assert result.risk_budget_jpy == Decimal("500")
    assert result.proposed_risk_jpy <= result.risk_budget_jpy
    assert result.proposed_notional_jpy <= Decimal("20000")
    assert result.remaining_cash_after_proposal_jpy >= Decimal("20000")


def test_daily_loss_and_trade_limits_trigger_kill_switch():
    result = PortfolioRiskEngine().evaluate(
        portfolio(realized_pnl_today_jpy="-2000"), candidate(), now_ms=NOW
    )
    assert result.decision == "rejected"
    assert "daily_loss_limit_reached" in result.reasons

    too_many = PortfolioRiskEngine().evaluate(
        portfolio(trades_today=8), candidate(), now_ms=NOW
    )
    assert "daily_trade_count_limit_reached" in too_many.reasons


def test_consecutive_losses_and_cooldown_block_new_entry():
    too_many = PortfolioRiskEngine().evaluate(
        portfolio(consecutive_losses=3), candidate(), now_ms=NOW
    )
    assert "consecutive_loss_limit_reached" in too_many.reasons

    cooldown = PortfolioRiskEngine().evaluate(
        portfolio(last_loss_at_ms=NOW - 5 * 60_000), candidate(), now_ms=NOW
    )
    assert "post_loss_cooldown_active" in cooldown.reasons


def test_no_averaging_down_and_existing_missing_stop_fail_closed():
    held = PaperPosition(
        pair="btc_jpy", quantity="1", average_entry_price="100",
        current_mark_price="101", stop_loss_price="95",
    )
    same_pair = PortfolioRiskEngine().evaluate(
        portfolio(open_positions=[held]), candidate(), now_ms=NOW
    )
    assert "position_already_open_no_averaging_down" in same_pair.reasons

    no_stop = held.model_copy(update={"stop_loss_price": None})
    missing_stop = PortfolioRiskEngine().evaluate(
        portfolio(open_positions=[no_stop]), candidate(pair="eth_jpy"), now_ms=NOW
    )
    assert missing_stop.decision == "rejected"
    assert "existing_position_stop_missing" in missing_stop.reasons


def test_missing_research_approval_invalid_stop_and_live_mode_are_rejected():
    unapproved = PortfolioRiskEngine().evaluate(
        portfolio(), candidate(research_candidate_approved=False), now_ms=NOW
    )
    assert "strategy_research_candidate_not_approved" in unapproved.reasons

    bad_stop = PortfolioRiskEngine().evaluate(
        portfolio(), candidate(stop_reference_price="100"), now_ms=NOW
    )
    assert "invalid_or_missing_long_spot_stop" in bad_stop.reasons

    live = PortfolioRiskEngine().evaluate(
        portfolio(), candidate(), now_ms=NOW, paper_mode=False
    )
    assert "paper_mode_only_live_execution_is_disabled" in live.reasons


def test_exposure_and_position_limits_are_respected():
    positions = [
        PaperPosition(
            pair="eth_jpy", quantity="200", average_entry_price="100",
            current_mark_price="100", stop_loss_price="99.5",
        )
    ]
    result = PortfolioRiskEngine().evaluate(
        portfolio(open_positions=positions, available_cash_jpy="100000"),
        candidate(), now_ms=NOW,
    )
    assert result.decision == "paper_approved"
    assert result.existing_exposure_jpy == Decimal("20000")
    assert result.proposed_notional_jpy <= Decimal("40000")


def test_exchange_minimum_blocks_too_small_order():
    result = PortfolioRiskEngine().evaluate(
        portfolio(available_cash_jpy="100"), candidate(minimum_order_amount="10"), now_ms=NOW
    )
    assert result.decision == "rejected"
    assert "proposed_quantity_below_exchange_minimum" in result.reasons
