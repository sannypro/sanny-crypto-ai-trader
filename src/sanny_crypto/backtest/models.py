"""Bounded, reproducible historical replay request and result contracts."""
import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

StrategyName = Literal["trend_pullback", "confirmed_breakout"]


class ReplayBar(BaseModel):
    timestamp_ms: int = Field(ge=0, description="UTC Unix milliseconds at candle open")
    open: Decimal = Field(gt=0)
    high: Decimal = Field(gt=0)
    low: Decimal = Field(gt=0)
    close: Decimal = Field(gt=0)
    volume: Decimal = Field(ge=0)

    @model_validator(mode="after")
    def validate_ohlc(self):
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("Candle high must be at least open, close and low.")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("Candle low must be at most open, close and high.")
        return self


class ReplaySignal(BaseModel):
    decision_at_ms: int = Field(ge=0, description="Decision timestamp at the closed candle boundary")
    strategy: StrategyName
    research_candidate_approved: bool
    signal_reference_close: Decimal = Field(gt=0)
    stop_distance_bps: Decimal = Field(gt=0, le=5000)
    target_distance_bps: Decimal = Field(gt=0, le=10000)
    minimum_order_amount: Decimal = Field(default=Decimal("0"), ge=0)
    amount_step: Decimal = Field(default=Decimal("0.00000001"), gt=0)


class BacktestRequest(BaseModel):
    pair: str
    bars: list[ReplayBar] = Field(min_length=2, max_length=10000)
    signals: list[ReplaySignal] = Field(default_factory=list, max_length=2000)
    initial_capital_jpy: Decimal = Field(default=Decimal("100000"), gt=0, le=Decimal("1000000000"))
    fee_bps_per_side: Decimal = Field(default=Decimal("12"), ge=0, le=100)
    slippage_bps_per_side: Decimal = Field(default=Decimal("5"), ge=0, le=500)
    spread_bps_round_trip: Decimal = Field(default=Decimal("10"), ge=0, le=1000)
    risk_per_trade_pct: Decimal = Field(default=Decimal("0.5"), gt=0, le=5)
    max_position_pct: Decimal = Field(default=Decimal("20"), gt=0, le=100)
    cash_reserve_pct: Decimal = Field(default=Decimal("20"), ge=0, lt=100)
    max_holding_bars: int = Field(default=30, ge=1, le=1000)
    maximum_entry_gap_bps: Decimal = Field(default=Decimal("30"), ge=0, le=2000)
    run_stress_scenarios: bool = True

    @field_validator("pair")
    @classmethod
    def validate_pair(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not re.fullmatch(r"[a-z0-9]{2,20}_[a-z0-9]{2,20}", normalized):
            raise ValueError("Pair must use Bitbank pair format, for example btc_jpy.")
        return normalized

    @model_validator(mode="after")
    def validate_series(self):
        timestamps = [bar.timestamp_ms for bar in self.bars]
        if any(right <= left for left, right in zip(timestamps, timestamps[1:])):
            raise ValueError("Replay bars must have strictly increasing timestamps.")
        closes = {bar.timestamp_ms + 60_000: bar.close for bar in self.bars}
        decisions = [signal.decision_at_ms for signal in self.signals]
        if len(decisions) != len(set(decisions)):
            raise ValueError("At most one replay signal is allowed per decision timestamp.")
        for signal in self.signals:
            if signal.decision_at_ms not in closes:
                raise ValueError("Each replay signal must align to a supplied closed 1-minute candle.")
            if closes[signal.decision_at_ms] != signal.signal_reference_close:
                raise ValueError("Signal reference close must match the close at its decision timestamp.")
        return self


class ReplayTrade(BaseModel):
    strategy: StrategyName
    entry_decision_at_ms: int
    entry_at_ms: int
    exit_at_ms: int
    entry_price: Decimal
    exit_price: Decimal
    quantity: Decimal
    entry_notional_jpy: Decimal
    gross_pnl_jpy: Decimal
    entry_fee_jpy: Decimal
    exit_fee_jpy: Decimal
    total_fees_jpy: Decimal
    net_pnl_jpy: Decimal
    return_bps: Decimal
    holding_bars: int
    exit_reason: Literal["stop_loss", "take_profit", "time_exit", "data_gap_exit", "end_of_history"]


class SkippedSignal(BaseModel):
    decision_at_ms: int
    strategy: StrategyName
    reason: str


class BacktestMetrics(BaseModel):
    initial_capital_jpy: Decimal
    final_equity_jpy: Decimal
    net_pnl_jpy: Decimal
    net_return_pct: Decimal
    buy_and_hold_return_pct: Decimal
    maximum_drawdown_pct: Decimal
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate_pct: Decimal
    average_win_jpy: Decimal
    average_loss_jpy: Decimal
    profit_factor: Decimal | None = None
    expectancy_per_trade_jpy: Decimal
    best_trade_jpy: Decimal
    worst_trade_jpy: Decimal
    total_fees_jpy: Decimal
    exposure_time_pct: Decimal
    maximum_consecutive_losses: int


class BacktestScenarioResult(BaseModel):
    scenario: str
    slippage_bps_per_side: Decimal
    spread_bps_round_trip: Decimal
    extra_stop_gap_bps: Decimal
    metrics: BacktestMetrics
    trades: list[ReplayTrade]
    skipped_signals: list[SkippedSignal]
    note: str


class BacktestRunResponse(BaseModel):
    pair: str
    interval: Literal["1min"] = "1min"
    bar_count: int
    signal_count: int
    scenarios: list[BacktestScenarioResult]
    execution_enabled: bool = False
    order_submitted: bool = False
    note: str = (
        "Historical simulation is not a prediction. Replay signals are supplied explicitly and "
        "must have been generated without future data. OHLC bars cannot reproduce queue position "
        "or actual historical order-book fills."
    )
