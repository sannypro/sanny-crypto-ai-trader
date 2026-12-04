"""Normalized, decimal-safe Bitbank market-data models."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


CandleInterval = Literal[
    "1min", "5min", "15min", "30min", "1hour", "4hour",
    "8hour", "12hour", "1day", "1week", "1month",
]


class Ticker(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pair: str
    sell: Decimal | None = None
    buy: Decimal | None = None
    high: Decimal
    low: Decimal
    open: Decimal
    last: Decimal
    vol: Decimal
    timestamp: int = Field(ge=0)


class OrderBookLevel(BaseModel):
    price: Decimal
    amount: Decimal


class OrderBook(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pair: str
    asks: list[OrderBookLevel]
    bids: list[OrderBookLevel]
    timestamp: int | None = None
    sequence_id: str | None = None
    asks_over: Decimal = Field(default=Decimal("0"), ge=0)
    bids_under: Decimal = Field(default=Decimal("0"), ge=0)
    asks_under: Decimal = Field(default=Decimal("0"), ge=0)
    bids_over: Decimal = Field(default=Decimal("0"), ge=0)
    ask_market: Decimal = Field(default=Decimal("0"), ge=0)
    bid_market: Decimal = Field(default=Decimal("0"), ge=0)


class Transaction(BaseModel):
    model_config = ConfigDict(extra="ignore")
    transaction_id: int
    side: Literal["buy", "sell"]
    price: Decimal
    amount: Decimal
    executed_at: int


class Candle(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pair: str
    interval: CandleInterval
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    timestamp: int
