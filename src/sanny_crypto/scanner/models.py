"""Scanner output contracts; a quality rank is not a trade signal."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus


CandidateState = Literal["eligible", "rejected"]


class MarketCandidate(BaseModel):
    rank: int | None = None
    pair: str
    base_asset: str
    quote_asset: str
    exchange_status: str | None = None
    enabled: bool
    minimum_order_amount: Decimal
    maker_fee_rate_quote: Decimal | None = None
    taker_fee_rate_quote: Decimal | None = None
    last_price: Decimal | None = None
    best_bid: Decimal | None = None
    best_ask: Decimal | None = None
    spread_bps: Decimal | None = None
    volume_24h_base: Decimal | None = None
    estimated_turnover_24h_jpy: Decimal | None = None
    price_change_24h_pct: Decimal | None = None
    ticker_age_seconds: Decimal | None = None
    liquidity_score: int = Field(default=0, ge=0, le=100)
    spread_score: int = Field(default=0, ge=0, le=100)
    freshness_score: int = Field(default=0, ge=0, le=100)
    candidate_score: int = Field(default=0, ge=0, le=100)
    state: CandidateState
    rejection_reasons: list[str] = Field(default_factory=list)


class ScannerFilters(BaseModel):
    quote_currency: str = "JPY"
    minimum_turnover_24h_jpy: Decimal
    maximum_spread_bps: Decimal
    maximum_ticker_age_seconds: int
    requires_normal_exchange_status: bool = True
    requires_enabled_pair: bool = True
    requires_buy_and_sell_orders_enabled: bool = True


class MarketScannerResponse(BaseModel):
    generated_at_ms: int
    quote_currency: str = "JPY"
    universe_count: int
    ticker_count: int
    eligible_count: int
    rejected_count: int
    filters: ScannerFilters
    candidates: list[MarketCandidate]
    note: str = (
        "Candidate scores measure observable market-data quality only. They are not "
        "profit probabilities, expected returns, or buy/sell instructions."
    )
