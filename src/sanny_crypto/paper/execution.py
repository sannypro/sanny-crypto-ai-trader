"""Strict order-book-based full-fill simulation for paper trading only."""

from decimal import Decimal, InvalidOperation
import re
import time

from sanny_crypto.exchange.bitbank.models import OrderBook, OrderBookLevel
from sanny_crypto.paper.models import PaperExecutionLevelFill, PaperExecutionResult

ZERO = Decimal("0")
ONE = Decimal("1")
TEN_THOUSAND = Decimal("10000")
PAIR_PATTERN = re.compile(r"^[a-z0-9]{2,20}_[a-z0-9]{2,20}$")


class PaperExecutionRejected(ValueError):
    """The snapshot cannot support a defensible full simulated fill."""


class PaperExecutionSimulator:
    """Walks visible ask/bid depth and rejects stale, thin or excessive-slippage fills."""

    def __init__(
        self,
        *,
        maximum_book_age_seconds: int = 15,
        maximum_slippage_bps: Decimal = Decimal("40"),
    ) -> None:
        if maximum_book_age_seconds < 1:
            raise ValueError("Maximum order-book age must be at least one second.")
        try:
            slippage_limit = Decimal(maximum_slippage_bps)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError("Maximum slippage must be a valid decimal.") from exc
        if not slippage_limit.is_finite() or slippage_limit < ZERO:
            raise ValueError("Maximum slippage must be finite and non-negative.")
        self.maximum_book_age_seconds = maximum_book_age_seconds
        self.maximum_slippage_bps = slippage_limit

    @staticmethod
    def _levels(levels: list[OrderBookLevel], *, asks: bool) -> list[OrderBookLevel]:
        for level in levels:
            if (
                not level.price.is_finite()
                or not level.amount.is_finite()
                or level.price <= ZERO
                or level.amount < ZERO
            ):
                raise PaperExecutionRejected("Order book contains invalid price or amount levels.")
        positive = [level for level in levels if level.amount > ZERO]
        return sorted(positive, key=lambda level: level.price, reverse=not asks)

    def simulate(
        self,
        order_book: OrderBook,
        *,
        pair: str,
        side: str,
        quantity: Decimal,
        fee_bps_per_side: Decimal,
        now_ms: int | None = None,
    ) -> PaperExecutionResult:
        normalized_pair = pair.strip().lower()
        normalized_side = side.strip().lower()
        try:
            qty = Decimal(quantity)
            fee_bps = Decimal(fee_bps_per_side)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise PaperExecutionRejected("Quantity and fee must be valid decimal values.") from exc
        if not PAIR_PATTERN.fullmatch(normalized_pair) or order_book.pair.strip().lower() != normalized_pair:
            raise PaperExecutionRejected("Order-book pair does not match the requested pair.")
        if normalized_side not in {"buy", "sell"}:
            raise PaperExecutionRejected("Paper spot execution supports BUY to open and SELL to close only.")
        if not qty.is_finite() or qty <= ZERO:
            raise PaperExecutionRejected("Requested quantity must be finite and positive.")
        if not fee_bps.is_finite() or fee_bps < ZERO or fee_bps > Decimal("1000"):
            raise PaperExecutionRejected("Fee rate must be finite and between 0 and 1000 bps per side.")
        if order_book.timestamp is None:
            raise PaperExecutionRejected("Order book is missing its exchange timestamp.")

        now = now_ms if now_ms is not None else int(time.time() * 1000)
        age_ms = now - order_book.timestamp
        if age_ms < 0:
            raise PaperExecutionRejected("Future-dated order books are not accepted for paper fills.")
        if age_ms > self.maximum_book_age_seconds * 1000:
            raise PaperExecutionRejected("Order book is stale for paper execution.")
        if order_book.asks_under > ZERO or order_book.bids_over > ZERO:
            raise PaperExecutionRejected("Order book reports crossed circuit-break depth.")

        try:
            asks = self._levels(order_book.asks, asks=True)
            bids = self._levels(order_book.bids, asks=False)
        except PaperExecutionRejected:
            raise
        if not asks or not bids:
            raise PaperExecutionRejected("Both ask and bid sides must contain positive depth.")
        best_ask = asks[0].price
        best_bid = bids[0].price
        if best_ask <= best_bid:
            raise PaperExecutionRejected("Locked or crossed order books cannot be paper-executed.")

        levels = asks if normalized_side == "buy" else bids
        top_price = best_ask if normalized_side == "buy" else best_bid
        remaining = qty
        notional = ZERO
        level_fills: list[PaperExecutionLevelFill] = []
        for level in levels:
            taken = min(remaining, level.amount)
            if taken <= ZERO:
                continue
            level_notional = taken * level.price
            notional += level_notional
            level_fills.append(PaperExecutionLevelFill(
                price=level.price,
                quantity=taken,
                notional_jpy=level_notional,
            ))
            remaining -= taken
            if remaining == ZERO:
                break

        if remaining > ZERO:
            raise PaperExecutionRejected(
                f"Insufficient {'ask' if normalized_side == 'buy' else 'bid'} depth for a full fill."
            )

        average_price = notional / qty
        if normalized_side == "buy":
            slippage_bps = (average_price - top_price) / top_price * TEN_THOUSAND
        else:
            slippage_bps = (top_price - average_price) / top_price * TEN_THOUSAND
        if slippage_bps < ZERO:
            raise PaperExecutionRejected("Order-book levels produced an invalid negative slippage estimate.")
        if slippage_bps > self.maximum_slippage_bps:
            raise PaperExecutionRejected("Estimated paper-fill slippage exceeds the configured limit.")

        estimated_fee = notional * fee_bps / TEN_THOUSAND
        return PaperExecutionResult(
            pair=normalized_pair,
            side=normalized_side,
            quantity=qty,
            average_fill_price=average_price,
            notional_jpy=notional,
            fee_bps_per_side=fee_bps,
            estimated_fee_jpy=estimated_fee,
            top_of_book_price=top_price,
            slippage_bps=slippage_bps,
            book_timestamp_ms=order_book.timestamp,
            book_age_seconds=Decimal(age_ms) / Decimal("1000"),
            simulated_at_ms=now,
            levels_consumed=level_fills,
        )
