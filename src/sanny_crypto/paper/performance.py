"""Ledger-derived paper performance with fresh market marks for unrealized P&L."""

from decimal import Decimal

from sanny_crypto.paper.models import PaperPerformanceReport


class PaperPerformanceService:
    def __init__(
        self,
        *,
        paper_ledger_repository,
        market_client,
        maximum_ticker_age_seconds: int = 90,
        quote_currency: str = "JPY",
        timezone_name: str = "Asia/Tokyo",
    ) -> None:
        self.paper_ledger_repository = paper_ledger_repository
        self.market_client = market_client
        self.maximum_ticker_age_seconds = maximum_ticker_age_seconds
        self.quote_currency = quote_currency.strip().upper()
        self.timezone_name = timezone_name

    async def get_report(self, *, now_ms: int) -> PaperPerformanceReport:
        portfolio = await self.paper_ledger_repository.get_portfolio_snapshot(limit=1)
        marks = {}
        if portfolio.open_positions:
            tickers = await self.market_client.get_tickers(
                quote_currency=self.quote_currency
            )
            ticker_by_pair = {item.pair.strip().lower(): item for item in tickers}
            for position in portfolio.open_positions:
                ticker = ticker_by_pair.get(position.pair.strip().lower())
                if ticker is None:
                    raise ValueError(
                        f"Fresh ticker mark is unavailable for open position {position.pair}."
                    )
                age_ms = now_ms - ticker.timestamp
                if age_ms < 0 or age_ms > self.maximum_ticker_age_seconds * 1000:
                    raise ValueError(
                        f"Ticker mark is stale or future-dated for open position {position.pair}."
                    )
                marks[position.pair] = ticker.last

        risk = await self.paper_ledger_repository.get_risk_snapshot(
            mark_prices_jpy=marks,
            now_ms=now_ms,
            timezone_name=self.timezone_name,
        )
        summary = await self.paper_ledger_repository.get_performance_ledger_summary()
        marked_value = risk.current_open_exposure_jpy
        unrealized = sum(
            (
                marks[position.pair] * position.quantity - position.cost_basis_jpy
                for position in portfolio.open_positions
            ),
            Decimal("0"),
        )
        initial = summary["initial_cash_jpy"]
        equity = risk.equity_jpy
        total_pnl = equity - initial
        daily_return = (
            risk.daily_pnl_jpy * Decimal("100") / risk.day_start_equity_jpy
            if risk.day_start_equity_jpy > 0 else Decimal("0")
        )
        return PaperPerformanceReport(
            generated_at_ms=now_ms,
            initial_cash_jpy=initial,
            cash_balance_jpy=summary["cash_balance_jpy"],
            marked_position_value_jpy=marked_value,
            unrealized_pnl_jpy=unrealized,
            realized_pnl_jpy=summary["net_realized_pnl_jpy"],
            total_pnl_jpy=total_pnl,
            equity_jpy=equity,
            total_return_pct=(
                total_pnl * Decimal("100") / initial if initial > 0 else Decimal("0")
            ),
            daily_pnl_jpy=risk.daily_pnl_jpy,
            daily_return_pct=daily_return,
            total_orders=summary["total_orders"],
            buy_orders=summary["buy_orders"],
            sell_orders=summary["sell_orders"],
            total_fills=summary["total_fills"],
            realized_exit_count=summary["realized_exit_count"],
            winning_exits=summary["winning_exits"],
            losing_exits=summary["losing_exits"],
            breakeven_exits=summary["breakeven_exits"],
            win_rate_pct=summary["win_rate_pct"],
            gross_profit_jpy=summary["gross_profit_jpy"],
            gross_loss_jpy=summary["gross_loss_jpy"],
            profit_factor=summary["profit_factor"],
            average_winning_exit_jpy=summary["average_winning_exit_jpy"],
            average_losing_exit_jpy=summary["average_losing_exit_jpy"],
            total_fees_jpy=summary["total_fees_jpy"],
            buy_turnover_jpy=summary["buy_turnover_jpy"],
            sell_turnover_jpy=summary["sell_turnover_jpy"],
            open_positions=len(portfolio.open_positions),
            active_positions=[item.pair for item in portfolio.open_positions],
        )
