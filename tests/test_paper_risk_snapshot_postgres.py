"""PostgreSQL integration coverage for consolidated locked paper risk snapshot reads."""

import os
from decimal import Decimal

import pytest
from sqlalchemy import event

from sanny_crypto.paper.storage import (
    SQLAlchemyPaperLedgerRepository,
    paper_entry_decision_audits,
    paper_shadow_trade_outcomes,
)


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

@pytest.mark.asyncio
async def test_postgres_due_shadow_query_handles_millisecond_bigint_retry_timestamps():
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
        generated_at_ms = NOW - 60 * 60 * 1000 - 1
        audit_id = "shadow-bigint-retry-audit"
        async with repository.engine.begin() as connection:
            await connection.execute(paper_entry_decision_audits.insert().values(
                audit_id=audit_id,
                generated_at_ms=generated_at_ms,
                state="no_trade",
                scanner_eligible_pairs=0,
                pairs_evaluated=0,
                selected_pair=None,
                selected_strategy=None,
                selection_status=None,
                gemini_assessments_json={},
                python_validations_json={},
                rejection_reasons_json=[],
                execution_summary_json=None,
                decision_summary_json=None,
            ))
            await connection.execute(paper_shadow_trade_outcomes.insert().values(
                shadow_id="shadow-bigint-retry",
                audit_id=audit_id,
                generated_at_ms=generated_at_ms,
                pair="btc_jpy",
                strategy=None,
                blocked_stage="python",
                rejection_reasons_json=[],
                entry_price_jpy=Decimal("100"),
                entry_price_source="best_ask",
                fee_bps_per_side=Decimal("12"),
                slippage_bps_per_side=Decimal("5"),
                spread_cost_bps=Decimal("10"),
                reference_notional_jpy=Decimal("10000"),
                horizon_results_json={
                    "1h": {
                        "status": "pending",
                        "last_checked_at_ms": NOW - 30_000,
                    },
                    "4h": {"status": "resolved"},
                    "24h": {"status": "resolved"},
                },
                all_horizons_resolved=False,
                created_at_ms=generated_at_ms,
                updated_at_ms=generated_at_ms,
            ))

        due = await repository.list_due_pending_shadow_trades(
            now_ms=NOW,
            retry_interval_ms=60_000,
            limit=250,
        )
        assert due == []
    finally:
        await repository.close()

