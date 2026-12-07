"""Canonical market-data event contracts shared across exchanges."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


MarketEventType = Literal["ticker", "trade", "order_book", "candle"]
MarketEventSource = Literal[
    "rest",
    "rest_historical",
    "socketio",
    "aggregated_trade",
]


class NormalizedMarketEvent(BaseModel):
    """Exchange-independent event envelope. All timestamps are Unix milliseconds."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=64, max_length=64)
    exchange: str = Field(default="bitbank", min_length=1)
    pair: str
    event_type: MarketEventType
    source: MarketEventSource
    event_timestamp_ms: int = Field(ge=0)
    received_at_ms: int = Field(ge=0)
    sequence_id: str | None = None
    payload: dict


class AggregatedCandle(BaseModel):
    """OHLCV bar built from executed trades."""

    model_config = ConfigDict(extra="forbid")

    exchange: str = "bitbank"
    pair: str
    interval: Literal["1min", "5min", "15min", "1hour", "4hour", "1day"]
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    timestamp: int = Field(ge=0)
    is_closed: bool = False


class IngestSummary(BaseModel):
    accepted: int = 0
    duplicates: int = 0
    stale: int = 0
    out_of_order: int = 0
    future_timestamp: int = 0
    # Internal diagnostics; excluded from API/model serialization.
    write_lock_wait_ms: int = Field(default=0, ge=0, exclude=True)
    repository_write_ms: int = Field(default=0, ge=0, exclude=True)
