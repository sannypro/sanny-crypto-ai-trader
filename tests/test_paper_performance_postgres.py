"""PostgreSQL integration coverage for paper performance summary read consolidation."""

import os
from decimal import Decimal

import pytest
from sqlalchemy import event

from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository


NOW = 1_800_000_000_000


@pytest.mark.asyncio
async def test_postgres_performance_summary_combines_account_and_order_reads():
    database_url = os.getenv("TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("TEST_POSTGRES_URL is not configured.")

    repository = SQLAlchemyPaperLedgerRepository(database_url)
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
            fee_jpy=Decimal("12"),
            idempotency_key="pg-summary-buy",
            now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy",
            side="sell",
            quantity=Decimal("0.001"),
            price=Decimal("11000000"),
            fee_jpy=Decimal("13.2"),
            idempotency_key="pg-summary-sell",
            now_ms=NOW + 1,
        )

        statements = []

        def count_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                statements.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_selects)
        try:
            summary = await repository.get_performance_ledger_summary()
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_selects)

        assert len(statements) == 4
        assert "paper_order_counts" in statements[0]
        assert "GROUP BY paper_fills.side" in statements[1]
        assert "sum(paper_fills.notional_jpy)" in statements[1]
        assert "sum(paper_fills.fee_jpy)" in statements[1]
        assert summary["initial_cash_jpy"] == Decimal("100000")
        assert summary["total_orders"] == 2
        assert summary["buy_orders"] == 1
        assert summary["sell_orders"] == 1
        assert summary["total_fills"] == 2
        assert summary["total_fees_jpy"] == Decimal("25.2")
        assert summary["realized_exit_count"] == 1
    finally:
        await repository.close()
