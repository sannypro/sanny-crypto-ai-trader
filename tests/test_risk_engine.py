from decimal import Decimal

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus
from sanny_crypto.risk.engine import PortfolioRiskEngine
from sanny_crypto.risk.models import PaperPortfolioSnapshot, RiskEvaluationRequest

NOW = 1_800_000_000_000


def pair(**overrides):
    values = {
        "name": "btc_jpy", "base_asset": "btc", "quote_asset": "jpy",
        "maker_fee_rate_quote": "0.0012", "taker_fee_rate_quote": "0.0012",
        "unit_amount": "0.0001", "is_enabled": True,
        "stop_order": False, "stop_order_and_cancel": False,
        "stop_buy_order": False, "stop_sell_order": False,
    }
    values.update(overrides)
    return BitbankPairInfo.model_validate(values)


def status(state="NORMAL", minimum="0.0001"):
    return BitbankPairStatus(pair="btc_jpy", status=state, min_amount=minimum)


def portfolio(**overrides):
    values = {
        "equity_jpy": "200000", "available_cash_jpy": "200000",
        "current_open_exposure_jpy": "0", "active_positions_count": 0,
        "day_start_equity_jpy": "200000", "daily_pnl_jpy": "0",
        "trades_today": 0, "consecutive_losses": 0,
        "open_position_pairs": [],
    }
    values.update(overrides)
    return PaperPortfolioSnapshot.model_validate(values)


def request(**overrides):
    values = {
        "pair": "btc_jpy", "entry_price": "10000000",
        "stop_price": "9900000", "target_price": "10200000",
        "portfolio": portfolio(), "strategy_candidate_approved": True,
        "market_data_fresh": True, "news_guard_clear": True,
        "order_book_state": "ready", "estimated_slippage_bps_per_side": "5",
        "spread_cost_buffer_bps": "10",
    }
    values.update(overrides)
    return RiskEvaluationRequest.model_validate(values)


def engine(**overrides):
    return PortfolioRiskEngine(**overrides)


def test_risk_sizing_caps_loss_and_uses_exchange_taker_fee():
    result = engine().evaluate(request(), pair_info=pair(), pair_status=status(), now_ms=NOW)
    assert result.state == "approved"
    assert result.side == "long_spot_only"
    assert result.taker_fee_bps_per_side == Decimal("12.0000")
    assert result.estimated_round_trip_cost_bps == Decimal("44.0000")
    assert result.approved_quantity > 0
    assert result.approved_notional_jpy <= Decimal("40000")
    assert result.estimated_stop_loss_including_costs_jpy <= result.risk_budget_jpy
    assert result.estimated_risk_pct_of_equity <= Decimal("0.5")


def test_risk_engine_fails_closed_for_stale_news_book_and_strategy():
    result = engine().evaluate(
        request(market_data_fresh=False, news_guard_clear=False,
                order_book_state="unavailable", strategy_candidate_approved=False),
        pair_info=pair(), pair_status=status(), now_ms=NOW,
    )
    assert result.state == "blocked"
    assert "market_data_not_fresh" in result.rejection_reasons
    assert "news_guard_not_clear" in result.rejection_reasons
    assert "order_book_unavailable" in result.rejection_reasons
    assert "strategy_candidate_not_approved" in result.rejection_reasons
    assert result.approved_quantity == 0


def test_daily_loss_trade_count_exposure_and_position_limits_block_new_entries():
    result = engine().evaluate(
        request(portfolio=portfolio(
            daily_pnl_jpy="-4000", trades_today=8,
            active_positions_count=3, current_open_exposure_jpy="100000",
        )),
        pair_info=pair(), pair_status=status(), now_ms=NOW,
    )
    assert result.state == "blocked"
    assert "daily_loss_limit_reached" in result.rejection_reasons
    assert "maximum_daily_trade_count_reached" in result.rejection_reasons
    assert "maximum_open_positions_reached" in result.rejection_reasons


def test_consecutive_loss_and_cooldown_block_new_entries():
    result = engine().evaluate(
        request(portfolio=portfolio(
            consecutive_losses=3, last_loss_at_ms=NOW - 60_000,
        )),
        pair_info=pair(), pair_status=status(), now_ms=NOW,
    )
    assert "maximum_consecutive_losses_reached" in result.rejection_reasons
    assert "post_loss_cooldown_active" in result.rejection_reasons


def test_kill_switch_and_pair_status_suspend_entries():
    result = engine(kill_switch_enabled=True).evaluate(
        request(), pair_info=pair(), pair_status=status("HALT"), now_ms=NOW,
    )
    assert result.state == "blocked"
    assert "emergency_kill_switch_enabled" in result.rejection_reasons
    assert "pair_exchange_status_halt" in result.rejection_reasons


def test_invalid_long_spot_stop_target_and_duplicate_pair_are_rejected():
    result = engine().evaluate(
        request(stop_price="10000000", target_price="9900000",
                portfolio=portfolio(open_position_pairs=["BTC_JPY"])),
        pair_info=pair(), pair_status=status(), now_ms=NOW,
    )
    assert result.state == "blocked"
    assert "spot_stop_must_be_below_entry_price" in result.rejection_reasons
    assert "long_spot_target_must_be_above_entry_price" in result.rejection_reasons
    assert "position_already_open_for_pair" in result.rejection_reasons


def test_quantity_respects_available_cash_and_exchange_minimum():
    result = engine().evaluate(
        request(portfolio=portfolio(available_cash_jpy="500")),
        pair_info=pair(), pair_status=status(), now_ms=NOW,
    )
    assert result.state == "blocked"
    assert "calculated_quantity_below_exchange_minimum" in result.rejection_reasons
