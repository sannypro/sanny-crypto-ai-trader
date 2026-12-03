from decimal import Decimal

from sanny_crypto.exchange.bitbank.models import OrderBook, OrderBookLevel
from sanny_crypto.microstructure.engine import OrderBookMicrostructureEngine

NOW = 1_800_000_000_000


def level(price, amount):
    return OrderBookLevel(price=Decimal(str(price)), amount=Decimal(str(amount)))


def book(*, timestamp=NOW - 1000, asks=None, bids=None, **extra):
    return OrderBook(
        pair="btc_jpy", timestamp=timestamp, sequence_id="123",
        asks=asks or [level("100.10", "10"), level("100.20", "10")],
        bids=bids or [level("99.90", "10"), level("99.80", "10")],
        **extra,
    )


def test_microstructure_calculates_spread_depth_imbalance_and_market_impact():
    result = OrderBookMicrostructureEngine().analyze(
        book(), requested_notional_jpy=Decimal("1000"), now_ms=NOW
    )
    assert result.state == "ready"
    assert result.spread_bps is not None and result.spread_bps > 0
    assert result.depth_10_bps is not None and result.depth_25_bps is not None
    assert result.depth_50_bps is not None
    assert result.buy_fill_ratio_pct == Decimal("100")
    assert result.sell_fill_ratio_pct == Decimal("100")
    assert result.estimated_buy_slippage_bps is not None
    assert result.estimated_sell_slippage_bps is not None
    assert result.sequence_id == "123"


def test_microstructure_fails_closed_for_stale_or_missing_depth():
    engine = OrderBookMicrostructureEngine(maximum_book_age_seconds=15)
    stale = engine.analyze(book(timestamp=NOW - 20_000), requested_notional_jpy=Decimal("1000"), now_ms=NOW)
    missing = engine.analyze(
        OrderBook(pair="btc_jpy", asks=[], bids=[], timestamp=None),
        requested_notional_jpy=Decimal("1000"), now_ms=NOW,
    )
    assert stale.state == "rejected" and "book_stale" in stale.state_flags
    assert missing.state == "unavailable" and "book_timestamp_missing" in missing.state_flags


def test_microstructure_rejects_crossed_book_and_insufficient_depth():
    engine = OrderBookMicrostructureEngine()
    crossed = engine.analyze(
        book(asks=[level("99.8", "10")], bids=[level("100.2", "10")]),
        requested_notional_jpy=Decimal("1000"), now_ms=NOW,
    )
    thin = engine.analyze(
        book(asks=[level("100.1", "0.1")], bids=[level("99.9", "0.1")]),
        requested_notional_jpy=Decimal("1000"), now_ms=NOW,
    )
    assert crossed.state == "rejected" and "locked_or_crossed_book" in crossed.state_flags
    assert thin.state == "rejected"
    assert "insufficient_ask_depth_for_notional" in thin.state_flags
    assert "insufficient_bid_depth_for_notional" in thin.state_flags


def test_microstructure_detects_large_ticker_to_book_mid_dislocation():
    engine = OrderBookMicrostructureEngine(maximum_ticker_dislocation_bps=Decimal("20"))
    result = engine.analyze(
        book(), requested_notional_jpy=Decimal("1000"),
        reference_mid_price=Decimal("101"), now_ms=NOW,
    )
    assert result.state == "rejected" and "ticker_book_mid_dislocation" in result.state_flags


def test_microstructure_flags_invalid_negative_depth_levels():
    result = OrderBookMicrostructureEngine().analyze(
        book(asks=[level("100", "-1")]),
        requested_notional_jpy=Decimal("100"), now_ms=NOW,
    )
    assert result.state == "rejected" and "invalid_order_book_level" in result.state_flags


def test_microstructure_rejects_circuit_break_crossed_depth_flags():
    result = OrderBookMicrostructureEngine().analyze(
        book(asks_under=Decimal("0.1")), requested_notional_jpy=Decimal("1000"), now_ms=NOW
    )
    assert result.state == "rejected"
    assert "circuit_break_crossed_depth" in result.state_flags
