from decimal import Decimal
from types import SimpleNamespace

import pytest

from sanny_crypto.paper.performance import PaperPerformanceService
from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository

NOW = 1_800_000_000_000


class FakeMarket:
    def __init__(self, *, timestamp=NOW, last="10500000"):
        self.timestamp = timestamp
        self.last = Decimal(last)

    async def get_tickers(self, quote_currency=None):
        return [
            SimpleNamespace(
                pair="btc_jpy",
                timestamp=self.timestamp,
                last=self.last,
            )
        ]


@pytest.mark.asyncio
async def test_performance_ledger_summary_combines_account_and_order_reads(tmp_path):
    from sqlalchemy import event

    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'performance-summary-reads.db'}"
    )
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW - 1,
        )

        def count_summary_selects():
            statements = []

            def count(_connection, _cursor, statement, _parameters, _context, _many):
                if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                    statements.append(statement)

            event.listen(repository.engine.sync_engine, "before_cursor_execute", count)
            return statements, count

        empty_statements, empty_listener = count_summary_selects()
        try:
            empty = await repository.get_performance_ledger_summary()
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", empty_listener)
        assert len(empty_statements) == 4
        assert empty["initial_cash_jpy"] == Decimal("100000")
        assert empty["total_orders"] == 0
        assert empty["buy_orders"] == 0
        assert empty["sell_orders"] == 0

        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("12"),
            idempotency_key="summary-query-buy", now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("0.001"),
            price=Decimal("11000000"), fee_jpy=Decimal("13.2"),
            idempotency_key="summary-query-sell", now_ms=NOW + 1,
        )

        populated_statements, populated_listener = count_summary_selects()
        try:
            summary = await repository.get_performance_ledger_summary()
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", populated_listener)

        assert len(populated_statements) == 4
        assert "paper_order_counts" in populated_statements[0]
        assert "GROUP BY paper_fills.side" in populated_statements[1]
        assert "sum(paper_fills.notional_jpy)" in populated_statements[1]
        assert "sum(paper_fills.fee_jpy)" in populated_statements[1]
        assert summary["initial_cash_jpy"] == Decimal("100000")
        assert summary["total_orders"] == 2
        assert summary["buy_orders"] == 1
        assert summary["sell_orders"] == 1
        assert summary["total_fills"] == 2
        assert abs(summary["total_fees_jpy"] - Decimal("25.2")) < Decimal("0.000001")
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_valuation_position_read_is_one_narrow_query(tmp_path):
    from sqlalchemy import event

    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'valuation-read.db'}"
    )
    try:
        await repository.initialize(now_ms=NOW - 1)
        assert await repository.get_open_positions_for_valuation() == []
        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("12"),
            idempotency_key="valuation-read-buy",
            now_ms=NOW,
        )
        statements = []

        def count_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_selects)
        try:
            positions = await repository.get_open_positions_for_valuation()
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_selects)

        assert len(statements) == 1
        assert "paper_positions.pair" in statements[0]
        assert "paper_positions.quantity" in statements[0]
        assert "paper_positions.cost_basis_jpy" in statements[0]
        assert "paper_position_controls" not in statements[0]
        assert positions == [{
            "pair": "btc_jpy",
            "quantity": Decimal("0.001"),
            "cost_basis_jpy": Decimal("10012"),
        }]

        portfolio_selects = []

        def count_portfolio_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith("SELECT"):
                portfolio_selects.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_portfolio_selects)
        try:
            portfolio = await repository.get_portfolio_snapshot(limit=1)
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_portfolio_selects)

        assert len(portfolio_selects) == 6
        assert [
            {
                "pair": item.pair,
                "quantity": item.quantity,
                "cost_basis_jpy": item.cost_basis_jpy,
            }
            for item in portfolio.open_positions
        ] == positions
        assert len(portfolio_selects) - len(statements) == 5
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_performance_report_marks_open_position_and_uses_ledger_fees(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'performance-open.db'}"
    )
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW - 1,
        )
        await repository.get_risk_snapshot(mark_prices_jpy={}, now_ms=NOW - 1)
        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("12"),
            idempotency_key="perf-open-buy",
            now_ms=NOW,
            position_rules={
                "stop_price_jpy": Decimal("9900000"),
                "target_price_jpy": Decimal("11000000"),
                "trailing_stop_bps": Decimal("100"),
                "high_watermark_price_jpy": Decimal("10000000"),
                "unit_amount": Decimal("0.0001"),
                "minimum_amount": Decimal("0.0001"),
            },
        )
        service = PaperPerformanceService(
            paper_ledger_repository=repository,
            market_client=FakeMarket(last="10500000"),
            maximum_ticker_age_seconds=90,
        )
        report = await service.get_report(now_ms=NOW)

        assert report.initial_cash_jpy == Decimal("100000")
        assert report.cash_balance_jpy == Decimal("89988")
        assert report.marked_position_value_jpy == Decimal("10500")
        assert report.unrealized_pnl_jpy == Decimal("488")
        assert report.realized_pnl_jpy == 0
        assert report.equity_jpy == Decimal("100488")
        assert report.total_pnl_jpy == Decimal("488")
        assert report.total_return_pct == Decimal("0.488")
        assert report.total_fees_jpy == Decimal("12")
        assert report.total_orders == 1
        assert report.buy_orders == 1
        assert report.open_positions == 1
        assert report.active_positions == ["btc_jpy"]
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_performance_report_counts_realized_sell_exit_and_profit_factor(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'performance-closed.db'}"
    )
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW - 1,
        )
        await repository.get_risk_snapshot(mark_prices_jpy={}, now_ms=NOW - 1)
        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("12"),
            idempotency_key="perf-closed-buy",
            now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy",
            side="sell",
            quantity=Decimal("0.001"),
            price=Decimal("11000000"),
            fee_jpy=Decimal("13.2"),
            idempotency_key="perf-closed-sell",
            now_ms=NOW + 1,
        )
        service = PaperPerformanceService(
            paper_ledger_repository=repository,
            market_client=FakeMarket(),
        )
        report = await service.get_report(now_ms=NOW + 2)

        assert report.open_positions == 0
        assert report.total_orders == 2
        assert report.buy_orders == 1
        assert report.sell_orders == 1
        assert report.realized_exit_count == 1
        assert report.winning_exits == 1
        assert report.losing_exits == 0
        assert report.win_rate_pct == Decimal("100")
        assert abs(report.realized_pnl_jpy - Decimal("974.8")) < Decimal("0.000001")
        assert abs(report.total_pnl_jpy - Decimal("974.8")) < Decimal("0.000001")
        assert abs(report.total_fees_jpy - Decimal("25.2")) < Decimal("0.000001")
        assert report.profit_factor is None
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_performance_report_refuses_stale_marks_for_open_positions(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'performance-stale.db'}"
    )
    try:
        await repository.initialize(now_ms=NOW - 1)
        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("12"),
            idempotency_key="perf-stale-buy",
            now_ms=NOW,
            position_rules={
                "stop_price_jpy": Decimal("9900000"),
                "target_price_jpy": Decimal("11000000"),
                "trailing_stop_bps": Decimal("100"),
                "high_watermark_price_jpy": Decimal("10000000"),
                "unit_amount": Decimal("0.0001"),
                "minimum_amount": Decimal("0.0001"),
            },
        )
        service = PaperPerformanceService(
            paper_ledger_repository=repository,
            market_client=FakeMarket(timestamp=NOW - 100_000),
            maximum_ticker_age_seconds=90,
        )
        with pytest.raises(ValueError, match="stale or future-dated"):
            await service.get_report(now_ms=NOW)
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_performance_report_with_zero_trades_is_exactly_flat(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'performance-zero.db'}"
    )
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        service = PaperPerformanceService(
            paper_ledger_repository=repository,
            market_client=FakeMarket(),
        )

        report = await service.get_report(now_ms=NOW + 1)

        assert report.initial_cash_jpy == Decimal("100000")
        assert report.cash_balance_jpy == Decimal("100000")
        assert report.marked_position_value_jpy == Decimal("0")
        assert report.unrealized_pnl_jpy == Decimal("0")
        assert report.realized_pnl_jpy == Decimal("0")
        assert report.total_pnl_jpy == Decimal("0")
        assert report.equity_jpy == Decimal("100000")
        assert report.total_return_pct == Decimal("0")
        assert report.daily_pnl_jpy == Decimal("0")
        assert report.daily_return_pct == Decimal("0")
        assert report.total_orders == 0
        assert report.total_fills == 0
        assert report.realized_exit_count == 0
        assert report.win_rate_pct == Decimal("0")
        assert report.profit_factor is None
        assert report.total_fees_jpy == Decimal("0")
        assert report.open_positions == 0
        assert report.active_positions == []
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_performance_report_reconciles_partial_sell_and_remaining_position(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'performance-partial.db'}"
    )
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW - 1,
        )
        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("10"),
            idempotency_key="perf-partial-buy",
            now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy",
            side="sell",
            quantity=Decimal("0.0006"),
            price=Decimal("10500000"),
            fee_jpy=Decimal("6.3"),
            idempotency_key="perf-partial-sell",
            now_ms=NOW + 1,
        )

        service = PaperPerformanceService(
            paper_ledger_repository=repository,
            market_client=FakeMarket(timestamp=NOW + 2, last="10500000"),
        )
        report = await service.get_report(now_ms=NOW + 2)

        assert abs(report.cash_balance_jpy - Decimal("96283.7")) < Decimal("0.000001")
        assert report.marked_position_value_jpy == Decimal("4200")
        assert abs(report.unrealized_pnl_jpy - Decimal("196")) < Decimal("0.000001")
        assert abs(report.realized_pnl_jpy - Decimal("287.7")) < Decimal("0.000001")
        assert abs(report.equity_jpy - Decimal("100483.7")) < Decimal("0.000001")
        assert abs(report.total_pnl_jpy - Decimal("483.7")) < Decimal("0.000001")
        assert abs(report.total_fees_jpy - Decimal("16.3")) < Decimal("0.000001")
        assert report.buy_turnover_jpy == Decimal("10000")
        assert report.sell_turnover_jpy == Decimal("6300")
        assert report.total_orders == 2
        assert report.total_fills == 2
        assert report.realized_exit_count == 1
        assert report.winning_exits == 1
        assert report.losing_exits == 0
        assert report.win_rate_pct == Decimal("100")
        assert report.open_positions == 1
        assert report.active_positions == ["btc_jpy"]
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_performance_report_reconciles_realized_loss_and_zero_profit_factor(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'performance-loss.db'}"
    )
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW - 1,
        )
        await repository.get_risk_snapshot(mark_prices_jpy={}, now_ms=NOW - 1)
        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("10"),
            idempotency_key="perf-loss-buy",
            now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy",
            side="sell",
            quantity=Decimal("0.001"),
            price=Decimal("9500000"),
            fee_jpy=Decimal("9.5"),
            idempotency_key="perf-loss-sell",
            now_ms=NOW + 1,
        )

        service = PaperPerformanceService(
            paper_ledger_repository=repository,
            market_client=FakeMarket(),
        )
        report = await service.get_report(now_ms=NOW + 2)

        assert abs(report.cash_balance_jpy - Decimal("99480.5")) < Decimal("0.000001")
        assert abs(report.equity_jpy - Decimal("99480.5")) < Decimal("0.000001")
        assert abs(report.realized_pnl_jpy - Decimal("-519.5")) < Decimal("0.000001")
        assert abs(report.total_pnl_jpy - Decimal("-519.5")) < Decimal("0.000001")
        assert abs(report.total_return_pct - Decimal("-0.5195")) < Decimal("0.000001")
        assert abs(report.total_fees_jpy - Decimal("19.5")) < Decimal("0.000001")
        assert report.buy_turnover_jpy == Decimal("10000")
        assert report.sell_turnover_jpy == Decimal("9500")
        assert report.total_orders == 2
        assert report.total_fills == 2
        assert report.realized_exit_count == 1
        assert report.winning_exits == 0
        assert report.losing_exits == 1
        assert report.breakeven_exits == 0
        assert report.win_rate_pct == Decimal("0")
        assert report.gross_profit_jpy == Decimal("0")
        assert abs(report.gross_loss_jpy - Decimal("519.5")) < Decimal("0.000001")
        assert report.profit_factor == Decimal("0")
        assert abs(report.average_losing_exit_jpy - Decimal("-519.5")) < Decimal("0.000001")
        assert report.open_positions == 0
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_performance_report_exposes_realized_and_open_strategy_attribution(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'performance-strategy-attribution.db'}"
    )
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW - 1,
        )
        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("10"),
            idempotency_key="attribution-buy",
            now_ms=NOW,
            metadata_json={"strategy": "trend_pullback"},
        )
        await repository.record_fill(
            pair="btc_jpy",
            side="sell",
            quantity=Decimal("0.0005"),
            price=Decimal("11000000"),
            fee_jpy=Decimal("5.5"),
            idempotency_key="attribution-partial-sell",
            now_ms=NOW + 1,
            metadata_json={"exit_reason": "take_profit"},
        )
        service = PaperPerformanceService(
            paper_ledger_repository=repository,
            market_client=FakeMarket(timestamp=NOW + 2, last="10500000"),
        )

        report = await service.get_report(now_ms=NOW + 2)

        assert len(report.strategy_attribution) == 1
        strategy = report.strategy_attribution[0]
        assert strategy.strategy == "trend_pullback"
        assert strategy.realized_exit_count == 1
        assert strategy.winning_exits == 1
        assert strategy.losing_exits == 0
        assert strategy.breakeven_exits == 0
        assert strategy.win_rate_pct == Decimal("100")
        assert strategy.net_realized_pnl_jpy == Decimal("489.5")
        assert strategy.gross_profit_jpy == Decimal("489.5")
        assert len(strategy.open_positions) == 1
        open_position = strategy.open_positions[0]
        assert open_position.pair == "btc_jpy"
        assert open_position.open_lot_count == 1
        assert abs(open_position.quantity - Decimal("0.0005")) < Decimal("1e-12")
        assert abs(open_position.cost_basis_jpy - Decimal("5005")) < Decimal("1e-9")
        assert abs(open_position.marked_position_value_jpy - Decimal("5250")) < Decimal("1e-9")
        assert abs(open_position.unrealized_pnl_jpy - Decimal("245")) < Decimal("1e-9")
        assert report.unattributed_realized_exit_count == 0
        assert report.unattributed_realized_pnl_jpy == Decimal("0")
        assert report.unattributed_open_positions == []
    finally:
        await repository.close()
