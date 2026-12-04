from decimal import Decimal

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus
from sanny_crypto.exchange.bitbank.models import Ticker
from sanny_crypto.scanner.engine import MarketScannerEngine

NOW = 1_800_000_000_000


def pair(name, **overrides):
    values = {
        "name": name, "base_asset": name.split("_")[0], "quote_asset": "jpy",
        "maker_fee_rate_quote": "0.0012", "taker_fee_rate_quote": "0.0012",
        "unit_amount": "0.01", "is_enabled": True, "stop_order": False,
        "stop_order_and_cancel": False, "stop_buy_order": False, "stop_sell_order": False,
    }
    values.update(overrides)
    return BitbankPairInfo.model_validate(values)


def status(name, state="NORMAL", min_amount="0.01"):
    return BitbankPairStatus(pair=name, status=state, min_amount=Decimal(min_amount))


def ticker(name, *, buy="99.95", sell="100.05", vol="100000", timestamp=NOW - 1000):
    return Ticker(
        pair=name, buy=Decimal(buy), sell=Decimal(sell), high=Decimal("110"),
        low=Decimal("90"), open=Decimal("95"), last=Decimal("100"),
        vol=Decimal(vol), timestamp=timestamp,
    )


def test_scanner_discovers_new_pairs_and_ranks_market_quality_not_direction():
    engine = MarketScannerEngine(minimum_turnover_24h_jpy=Decimal("5000000"))
    result = engine.scan(
        [pair("btc_jpy"), pair("atom_jpy"), pair("doge_jpy")],
        [status("btc_jpy"), status("atom_jpy"), status("doge_jpy")],
        [ticker("btc_jpy"), ticker("atom_jpy", vol="200000"), ticker("doge_jpy")],
        now_ms=NOW,
    )
    assert result.universe_count == 3
    assert result.eligible_count == 3
    assert result.candidates[0].rank == 1
    assert "ATOM" in {candidate.base_asset for candidate in result.candidates}
    assert all(candidate.state == "eligible" for candidate in result.candidates)
    assert "not" not in result.note.lower() or "profit" in result.note.lower()


def test_scanner_fails_closed_for_disabled_busy_stale_thin_and_missing_pairs():
    engine = MarketScannerEngine(
        minimum_turnover_24h_jpy=Decimal("5000000"),
        maximum_spread_bps=Decimal("30"), maximum_ticker_age_seconds=90,
    )
    pairs = [
        pair("off_jpy", is_enabled=False), pair("busy_jpy"), pair("wide_jpy"),
        pair("stale_jpy"), pair("empty_jpy"),
    ]
    statuses = [
        status("off_jpy"), status("busy_jpy", "BUSY"), status("wide_jpy"),
        status("stale_jpy"), status("empty_jpy"),
    ]
    tickers = [
        ticker("off_jpy"), ticker("busy_jpy"), ticker("wide_jpy", buy="99", sell="101"),
        ticker("stale_jpy", timestamp=NOW - 120_000),
    ]
    result = engine.scan(pairs, statuses, tickers, now_ms=NOW)
    rejected = {candidate.pair: candidate.rejection_reasons for candidate in result.candidates}
    assert "pair_disabled" in rejected["off_jpy"]
    assert "exchange_status_busy" in rejected["busy_jpy"]
    assert "spread_above_maximum" in rejected["wide_jpy"]
    assert "ticker_stale" in rejected["stale_jpy"]
    assert "ticker_unavailable" in rejected["empty_jpy"]
    assert result.eligible_count == 0


def test_scanner_fails_closed_when_ticker_has_no_best_bid_or_ask():
    engine = MarketScannerEngine()
    no_book_ticker = Ticker(
        pair="quiet_jpy", buy=None, sell=None, high=Decimal("110"),
        low=Decimal("90"), open=Decimal("95"), last=Decimal("100"),
        vol=Decimal("100000"), timestamp=NOW,
    )
    result = engine.scan(
        [pair("quiet_jpy")], [status("quiet_jpy")], [no_book_ticker], now_ms=NOW,
    )
    candidate = result.candidates[0]
    assert candidate.state == "rejected"
    assert "order_book_quote_unavailable" in candidate.rejection_reasons
    assert result.eligible_count == 0


def test_scanner_rejects_buy_or_sell_suspended_and_crossed_quotes():
    engine = MarketScannerEngine()
    pairs = [pair("stopped_jpy", stop_sell_order=True), pair("crossed_jpy")]
    result = engine.scan(
        pairs, [status("stopped_jpy"), status("crossed_jpy")],
        [ticker("stopped_jpy"), ticker("crossed_jpy", buy="100.1", sell="100")], now_ms=NOW,
    )
    reasons = {candidate.pair: candidate.rejection_reasons for candidate in result.candidates}
    assert "sell_orders_suspended" in reasons["stopped_jpy"]
    assert "locked_or_crossed_market" in reasons["crossed_jpy"]
