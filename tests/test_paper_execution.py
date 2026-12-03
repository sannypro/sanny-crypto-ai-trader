from decimal import Decimal

import pytest

from sanny_crypto.exchange.bitbank.models import OrderBook, OrderBookLevel
from sanny_crypto.paper.execution import PaperExecutionRejected, PaperExecutionSimulator

NOW = 1_800_000_000_000


def book(**overrides):
    values = {
        "pair": "btc_jpy",
        "asks": [
            OrderBookLevel(price=Decimal("101"), amount=Decimal("0.01")),
            OrderBookLevel(price=Decimal("102"), amount=Decimal("0.01")),
        ],
        "bids": [
            OrderBookLevel(price=Decimal("100"), amount=Decimal("0.01")),
            OrderBookLevel(price=Decimal("99"), amount=Decimal("0.01")),
        ],
        "timestamp": NOW,
    }
    values.update(overrides)
    return OrderBook.model_validate(values)


def simulator(**overrides):
    return PaperExecutionSimulator(**overrides)


def test_paper_buy_simulates_vwap_fee_and_slippage_across_ask_levels():
    result = simulator(maximum_slippage_bps=Decimal("40")).simulate(
        book(), pair="BTC_JPY", side="buy",
        quantity=Decimal("0.015"), fee_bps_per_side=Decimal("12"),
        now_ms=NOW + 1000,
    )
    assert result.state == "simulated_full_fill"
    assert result.average_fill_price == Decimal("152") / Decimal("0.015") / Decimal("1000")
    assert result.notional_jpy == Decimal("1520")
    assert result.estimated_fee_jpy == Decimal("1.824")
    assert result.top_of_book_price == Decimal("101")
    assert result.slippage_bps > 0
    assert len(result.levels_consumed) == 2
    assert result.levels_consumed[0].quantity == Decimal("0.01")
    assert result.levels_consumed[1].quantity == Decimal("0.005")


def test_paper_sell_simulates_vwap_across_bid_levels():
    result = simulator(maximum_slippage_bps=Decimal("40")).simulate(
        book(), pair="btc_jpy", side="sell",
        quantity=Decimal("0.015"), fee_bps_per_side=Decimal("12"),
        now_ms=NOW,
    )
    assert result.average_fill_price == Decimal("1495") / Decimal("15")
    assert result.notional_jpy == Decimal("1495")
    assert result.top_of_book_price == Decimal("100")
    assert result.slippage_bps > 0


def test_paper_simulator_rejects_stale_future_or_missing_timestamp():
    engine = simulator(maximum_book_age_seconds=15)
    with pytest.raises(PaperExecutionRejected, match="stale"):
        engine.simulate(
            book(), pair="btc_jpy", side="buy",
            quantity=Decimal("0.001"), fee_bps_per_side=Decimal("12"),
            now_ms=NOW + 15_001,
        )
    with pytest.raises(PaperExecutionRejected, match="Future-dated"):
        engine.simulate(
            book(timestamp=NOW + 1), pair="btc_jpy", side="buy",
            quantity=Decimal("0.001"), fee_bps_per_side=Decimal("12"),
            now_ms=NOW,
        )
    with pytest.raises(PaperExecutionRejected, match="missing"):
        engine.simulate(
            book(timestamp=None), pair="btc_jpy", side="buy",
            quantity=Decimal("0.001"), fee_bps_per_side=Decimal("12"),
            now_ms=NOW,
        )


def test_paper_simulator_rejects_insufficient_depth_and_excessive_slippage():
    with pytest.raises(PaperExecutionRejected, match="Insufficient"):
        simulator().simulate(
            book(), pair="btc_jpy", side="buy",
            quantity=Decimal("0.03"), fee_bps_per_side=Decimal("12"),
            now_ms=NOW,
        )
    with pytest.raises(PaperExecutionRejected, match="slippage"):
        simulator(maximum_slippage_bps=Decimal("10")).simulate(
            book(), pair="btc_jpy", side="buy",
            quantity=Decimal("0.015"), fee_bps_per_side=Decimal("12"),
            now_ms=NOW,
        )


def test_paper_simulator_rejects_invalid_pair_side_and_order_book():
    with pytest.raises(PaperExecutionRejected, match="does not match"):
        simulator().simulate(
            book(), pair="eth_jpy", side="buy",
            quantity=Decimal("0.001"), fee_bps_per_side=Decimal("12"),
            now_ms=NOW,
        )
    with pytest.raises(PaperExecutionRejected, match="BUY"):
        simulator().simulate(
            book(), pair="btc_jpy", side="short",
            quantity=Decimal("0.001"), fee_bps_per_side=Decimal("12"),
            now_ms=NOW,
        )
    with pytest.raises(PaperExecutionRejected, match="crossed"):
        simulator().simulate(
            book(bids=[OrderBookLevel(price=Decimal("102"), amount=Decimal("1"))]),
            pair="btc_jpy", side="buy",
            quantity=Decimal("0.001"), fee_bps_per_side=Decimal("12"),
            now_ms=NOW,
        )
    with pytest.raises(PaperExecutionRejected, match="circuit-break"):
        simulator().simulate(
            book(asks_under=Decimal("1")), pair="btc_jpy", side="buy",
            quantity=Decimal("0.001"), fee_bps_per_side=Decimal("12"),
            now_ms=NOW,
        )
