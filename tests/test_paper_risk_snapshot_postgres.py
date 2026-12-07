"""PostgreSQL integration coverage for consolidated locked paper risk snapshot reads."""

import os
from decimal import Decimal

import pytest
from sqlalchemy import event

from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository


NOW = 1_800_000_000_000


@pytest.mark.asyncio
async def test_postgres_risk_snapshot_combines_account_lock_and_open_positions():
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
        statements = []

        def capture_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                statements.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", capture_selects)
        try:
            baseline = await repository.get_risk_snapshot(
                mark_prices_jpy={},
                now_ms=NOW,
            )
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", capture_selects)

        assert len(statements) == 4
        assert "FOR UPDATE OF paper_accounts" in statements[0]
        assert "LEFT OUTER JOIN paper_positions" in statements[0]
        assert baseline.equity_jpy == Decimal("100000")
        assert baseline.open_position_pairs == []

        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("10"),
            idempotency_key="pg-risk-snapshot-buy",
            now_ms=NOW + 1,
        )
        statements.clear()
        event.listen(repository.engine.sync_engine, "before_cursor_execute", capture_selects)
        try:
            marked = await repository.get_risk_snapshot(
                mark_prices_jpy={"btc_jpy": Decimal("9000000")},
                now_ms=NOW + 2,
            )
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", capture_selects)

        assert len(statements) == 4
        assert "FOR UPDATE OF paper_accounts" in statements[0]
        assert "LEFT OUTER JOIN paper_positions" in statements[0]
        assert marked.available_cash_jpy == Decimal("89990")
        assert marked.current_open_exposure_jpy == Decimal("9000")
        assert marked.equity_jpy == Decimal("98990")
        assert marked.trades_today == 1
        assert marked.open_position_pairs == ["btc_jpy"]
    finally:
        await repository.close()
