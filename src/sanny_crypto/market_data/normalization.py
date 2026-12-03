"""Convert Bitbank DTOs and stream payloads into canonical events."""

import hashlib
import json
import re
import time
from typing import Any

from sanny_crypto.exchange.bitbank.models import Candle, OrderBook, Ticker, Transaction
from sanny_crypto.market_data.models import NormalizedMarketEvent


_PAIR_PATTERN = re.compile(r"^[a-z0-9]{2,20}_[a-z0-9]{2,20}$")


def _event(
    *,
    pair: str,
    event_type: str,
    source: str,
    event_timestamp_ms: int,
    received_at_ms: int | None,
    payload: dict[str, Any],
    sequence_id: str | None = None,
    identity: str | None = None,
) -> NormalizedMarketEvent:
    normalized_pair = pair.strip().lower()
    if not _PAIR_PATTERN.fullmatch(normalized_pair):
        raise ValueError("Invalid market pair.")
    if event_timestamp_ms < 0:
        raise ValueError("Event timestamp must be a non-negative Unix millisecond value.")

    received = received_at_ms if received_at_ms is not None else int(time.time() * 1000)
    canonical = json.dumps(
        {
            "exchange": "bitbank",
            "pair": normalized_pair,
            "event_type": event_type,
            "source": source,
            "timestamp": event_timestamp_ms,
            "identity": identity,
            "payload": payload,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    event_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return NormalizedMarketEvent(
        event_id=event_id,
        exchange="bitbank",
        pair=normalized_pair,
        event_type=event_type,
        source=source,
        event_timestamp_ms=event_timestamp_ms,
        received_at_ms=received,
        sequence_id=sequence_id,
        payload=payload,
    )


def ticker_event(
    ticker: Ticker,
    *,
    source: str = "rest",
    received_at_ms: int | None = None,
) -> NormalizedMarketEvent:
    return _event(
        pair=ticker.pair,
        event_type="ticker",
        source=source,
        event_timestamp_ms=ticker.timestamp,
        received_at_ms=received_at_ms,
        payload=ticker.model_dump(mode="json"),
    )


def trade_event(
    pair: str,
    transaction: Transaction,
    *,
    source: str = "rest",
    received_at_ms: int | None = None,
) -> NormalizedMarketEvent:
    return _event(
        pair=pair,
        event_type="trade",
        source=source,
        event_timestamp_ms=transaction.executed_at,
        received_at_ms=received_at_ms,
        payload=transaction.model_dump(mode="json"),
        identity=str(transaction.transaction_id),
    )


def order_book_event(
    order_book: OrderBook,
    *,
    source: str = "rest",
    received_at_ms: int | None = None,
) -> NormalizedMarketEvent:
    if order_book.timestamp is None:
        raise ValueError("Order-book snapshot is missing its exchange timestamp.")
    return _event(
        pair=order_book.pair,
        event_type="order_book",
        source=source,
        event_timestamp_ms=order_book.timestamp,
        received_at_ms=received_at_ms,
        payload=order_book.model_dump(mode="json"),
        sequence_id=order_book.sequence_id,
    )


def candle_event(
    candle: Candle,
    *,
    source: str = "rest_historical",
    received_at_ms: int | None = None,
) -> NormalizedMarketEvent:
    return _event(
        pair=candle.pair,
        event_type="candle",
        source=source,
        event_timestamp_ms=candle.timestamp,
        received_at_ms=received_at_ms,
        payload=candle.model_dump(mode="json"),
        identity=f"{candle.interval}:{candle.timestamp}",
    )
