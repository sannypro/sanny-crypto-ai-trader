"""Backtest request and performance-report contracts."""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from sanny_crypto.strategy.models import StrategyName


class BacktestTrade(BaseModel):
    entry_signal_timestamp_ms: int
    entry_timestamp_ms: int
    exit_timestamp_ms: int
    entry_reference_price: Decimal
    entry_fill_price: Decimal
    exit_reference_price: Decimal
    exit_fill_price: Decimal
    quantity: Decimal
    gross_pnl_jpy: Decimal
    total_costs_jpy: Decimal
    net_pnl_jpy: Decimal
    net_return_pct: Decimal
    exit_reason: Literal["stop_loss", "take_profit", "time_exit", "end_of_data"]
    holding_bars: int


class BacktestMetrics(BaseModel):
    initial_capital_jpy: Decimal
    ending_equity_jpy: Decimal
    total_return_pct: Decimal
    buy_and_hold_return_pct: Decimal
    cash_benchmark_return_pct: Decimal = Decimal("0")
    max_drawdown_pct: Decimal
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate_pct: Decimal
    profit_factor: Decimal | None = None
    expectancy_per_trade_jpy: Decimal
    average_win_jpy: Decimal
    average_loss_jpy: Decimal
    total_fees_jpy: Decimal
    estimated_execution_costs_jpy: Decimal
    exposure_time_pct: Decimal
    max_consecutive_losses: int
    best_trade_jpy: Decimal
    worst_trade_jpy: Decimal
    daily_loss_limit_blocks: int
    cooldown_blocks: int


class StressScenarioResult(BaseModel):
    scenario: str
    total_return_pct: Decimal
    max_drawdown_pct: Decimal
    total_trades: int
    total_fees_jpy: Decimal
    estimated_execution_costs_jpy: Decimal
    ending_equity_jpy: Decimal


class BacktestResponse(BaseModel):
    pair: str
    strategy: StrategyName
    generated_at_ms: int
    first_candle_timestamp_ms: int
    last_candle_timestamp_ms: int
    candle_count_1m: int
    candle_count_5m: int
    candle_count_15m: int
    fee_source: Literal["bitbank_pair_metadata", "configured_assumption"]
    metrics: BacktestMetrics
    stress_scenarios: list[StressScenarioResult]
    trades: list[BacktestTrade] = Field(default_factory=list, max_length=500)
    historical_news_filter_applied: bool = False
    trade_execution_enabled: bool = False
    note: str = (
        "Historical simulation only. Signals use closed candles and enter on the next candle open. "
        "Actual fills, fees, slippage, liquidity, news and future market behavior can differ."
    )
