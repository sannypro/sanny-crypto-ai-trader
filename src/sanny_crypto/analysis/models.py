"""Input and output contracts for technical analysis."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from sanny_crypto.exchange.bitbank.models import CandleInterval


class AnalysisCandle(BaseModel):
    model_config = ConfigDict(extra="ignore")

    pair: str
    interval: CandleInterval
    open: Decimal = Field(gt=0)
    high: Decimal = Field(gt=0)
    low: Decimal = Field(gt=0)
    close: Decimal = Field(gt=0)
    volume: Decimal = Field(ge=0)
    timestamp: int = Field(ge=0)
    is_closed: bool | None = None


class IndicatorPoint(BaseModel):
    timestamp: int
    close: Decimal
    sma_20: Decimal | None = None
    ema_9: Decimal | None = None
    ema_21: Decimal | None = None
    ema_50: Decimal | None = None
    rsi_14: Decimal | None = None
    macd_line: Decimal | None = None
    macd_signal: Decimal | None = None
    macd_histogram: Decimal | None = None
    bollinger_upper: Decimal | None = None
    bollinger_middle: Decimal | None = None
    bollinger_lower: Decimal | None = None
    atr_14: Decimal | None = None
    rolling_vwap_20: Decimal | None = None


class PriceLevel(BaseModel):
    kind: Literal["support", "resistance"]
    price: Decimal
    touches: int = Field(ge=1)
    distance_pct: Decimal
    last_seen_timestamp: int


class MarketContext(BaseModel):
    price_vs_ema_21: Literal["above", "below", "unavailable"]
    rsi_state: Literal["oversold", "neutral", "overbought", "unavailable"]
    bollinger_position: Literal["below_lower", "within_bands", "above_upper", "unavailable"]


class TechnicalAnalysisResponse(BaseModel):
    pair: str
    interval: CandleInterval
    candle_count: int
    generated_at_ms: int
    latest: IndicatorPoint
    series: list[IndicatorPoint]
    support_levels: list[PriceLevel]
    resistance_levels: list[PriceLevel]
    context: MarketContext
    note: str = (
        "Indicators describe historical price data. They are not buy/sell instructions "
        "and do not guarantee future performance."
    )
