"""Deterministic order-book depth, imbalance and market-impact estimates."""
from decimal import Decimal
import time

from sanny_crypto.exchange.bitbank.models import OrderBook, OrderBookLevel
from sanny_crypto.microstructure.models import DepthBand, MicrostructureCandidate

ZERO = Decimal("0")
ONE = Decimal("1")
TEN_THOUSAND = Decimal("10000")


class OrderBookMicrostructureEngine:
    def __init__(
        self,
        *,
        maximum_book_age_seconds: int = 15,
        maximum_slippage_bps: Decimal = Decimal("40"),
        maximum_ticker_dislocation_bps: Decimal = Decimal("50"),
        future_tolerance_ms: int = 300_000,
    ) -> None:
        self.maximum_book_age_seconds = maximum_book_age_seconds
        self.maximum_slippage_bps = maximum_slippage_bps
        self.maximum_ticker_dislocation_bps = maximum_ticker_dislocation_bps
        self.future_tolerance_ms = future_tolerance_ms

    @staticmethod
    def _levels(levels: list[OrderBookLevel], *, asks: bool) -> list[OrderBookLevel]:
        if any(item.price <= ZERO or item.amount < ZERO for item in levels):
            raise ValueError("Order book contains a non-positive price or negative amount.")
        positive = [item for item in levels if item.amount > ZERO]
        return sorted(positive, key=lambda item: item.price, reverse=not asks)

    @staticmethod
    def _depth_band(
        bids: list[OrderBookLevel],
        asks: list[OrderBookLevel],
        mid: Decimal,
        band_bps: int,
    ) -> DepthBand:
        lower = mid * (ONE - Decimal(band_bps) / TEN_THOUSAND)
        upper = mid * (ONE + Decimal(band_bps) / TEN_THOUSAND)
        bid_depth = sum((level.price * level.amount for level in bids if level.price >= lower), ZERO)
        ask_depth = sum((level.price * level.amount for level in asks if level.price <= upper), ZERO)
        total = bid_depth + ask_depth
        imbalance = (bid_depth - ask_depth) / total if total > ZERO else ZERO
        return DepthBand(
            band_bps=band_bps, bid_depth_jpy=bid_depth, ask_depth_jpy=ask_depth,
            total_depth_jpy=total, imbalance=max(Decimal("-1"), min(ONE, imbalance)),
        )

    @staticmethod
    def _simulate_quote_notional(
        levels: list[OrderBookLevel], requested_notional: Decimal
    ) -> tuple[Decimal, Decimal, Decimal | None]:
        remaining = requested_notional
        filled_quote = ZERO
        filled_base = ZERO
        for level in levels:
            take_quote = min(remaining, level.price * level.amount)
            if take_quote <= ZERO:
                continue
            filled_base += take_quote / level.price
            filled_quote += take_quote
            remaining -= take_quote
            if remaining <= ZERO:
                break
        fill_ratio = min(ONE, filled_quote / requested_notional) * Decimal("100")
        average_price = filled_quote / filled_base if filled_base > ZERO and remaining <= ZERO else None
        return filled_quote, fill_ratio, average_price

    def analyze(
        self,
        order_book: OrderBook,
        *,
        requested_notional_jpy: Decimal,
        reference_mid_price: Decimal | None = None,
        now_ms: int | None = None,
    ) -> MicrostructureCandidate:
        if requested_notional_jpy <= ZERO:
            raise ValueError("Requested notional must be positive.")
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        flags: list[str] = []
        if order_book.timestamp is None:
            return MicrostructureCandidate(
                pair=order_book.pair, state="unavailable",
                requested_notional_jpy=requested_notional_jpy,
                state_flags=["book_timestamp_missing"],
            )
        age_ms = now - order_book.timestamp
        age_seconds = Decimal(age_ms) / Decimal("1000")
        if age_ms < -self.future_tolerance_ms:
            flags.append("book_timestamp_in_future")
        elif age_ms > self.maximum_book_age_seconds * 1000:
            flags.append("book_stale")
        try:
            asks = self._levels(order_book.asks, asks=True)
            bids = self._levels(order_book.bids, asks=False)
        except ValueError:
            return MicrostructureCandidate(
                pair=order_book.pair, state="rejected",
                book_timestamp_ms=order_book.timestamp, book_age_seconds=age_seconds,
                sequence_id=order_book.sequence_id, requested_notional_jpy=requested_notional_jpy,
                state_flags=["invalid_order_book_level"],
            )
        if not asks or not bids:
            flags.append("one_sided_or_empty_book")
            return MicrostructureCandidate(
                pair=order_book.pair, state="rejected",
                book_timestamp_ms=order_book.timestamp, book_age_seconds=age_seconds,
                sequence_id=order_book.sequence_id, requested_notional_jpy=requested_notional_jpy,
                state_flags=flags,
            )

        best_ask, best_bid = asks[0].price, bids[0].price
        if best_ask <= best_bid:
            flags.append("locked_or_crossed_book")
        mid = (best_ask + best_bid) / Decimal("2")
        spread = ((best_ask - best_bid) / mid) * TEN_THOUSAND
        bands = {band: self._depth_band(bids, asks, mid, band) for band in (10, 25, 50)}

        dislocation = None
        if reference_mid_price is not None and reference_mid_price > ZERO:
            dislocation = abs((mid - reference_mid_price) / reference_mid_price) * TEN_THOUSAND
            if dislocation > self.maximum_ticker_dislocation_bps:
                flags.append("ticker_book_mid_dislocation")

        buy_filled, buy_ratio, buy_average = self._simulate_quote_notional(asks, requested_notional_jpy)
        sell_filled, sell_ratio, sell_average = self._simulate_quote_notional(bids, requested_notional_jpy)
        buy_slippage = (
            ((buy_average - mid) / mid) * TEN_THOUSAND if buy_average is not None else None
        )
        sell_slippage = (
            ((mid - sell_average) / mid) * TEN_THOUSAND if sell_average is not None else None
        )
        if buy_average is None:
            flags.append("insufficient_ask_depth_for_notional")
        if sell_average is None:
            flags.append("insufficient_bid_depth_for_notional")
        if buy_slippage is not None and buy_slippage > self.maximum_slippage_bps:
            flags.append("estimated_buy_slippage_above_limit")
        if sell_slippage is not None and sell_slippage > self.maximum_slippage_bps:
            flags.append("estimated_sell_slippage_above_limit")

        blocking = {
            "book_timestamp_in_future", "book_stale", "one_sided_or_empty_book",
            "locked_or_crossed_book", "ticker_book_mid_dislocation",
            "insufficient_ask_depth_for_notional", "insufficient_bid_depth_for_notional",
            "estimated_buy_slippage_above_limit", "estimated_sell_slippage_above_limit",
        }
        state = "rejected" if any(flag in blocking for flag in flags) else "ready"
        return MicrostructureCandidate(
            pair=order_book.pair, state=state, book_timestamp_ms=order_book.timestamp,
            book_age_seconds=age_seconds, sequence_id=order_book.sequence_id,
            best_bid=best_bid, best_ask=best_ask, mid_price=mid, spread_bps=spread,
            ticker_mid_dislocation_bps=dislocation, depth_10_bps=bands[10],
            depth_25_bps=bands[25], depth_50_bps=bands[50],
            requested_notional_jpy=requested_notional_jpy,
            buy_filled_notional_jpy=buy_filled, sell_filled_notional_jpy=sell_filled,
            buy_fill_ratio_pct=buy_ratio, sell_fill_ratio_pct=sell_ratio,
            estimated_buy_slippage_bps=buy_slippage,
            estimated_sell_slippage_bps=sell_slippage,
            book_imbalance_25_bps=bands[25].imbalance, state_flags=flags,
        )
