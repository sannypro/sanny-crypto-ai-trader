"""PostgreSQL integration coverage for the optimized paper activity analytics path."""

import os
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository


NOW = 1_800_000_000_000


@pytest.mark.asyncio
async def test_postgres_activity_analytics_combines_period_reads_and_preserves_samples():
    database_url = os.getenv("TEST_POSTGRES_URL")
    if not database_url:
        pytest.skip("TEST_POSTGRES_URL is not configured.")

    repository = SQLAlchemyPaperLedgerRepository(database_url)
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        day_ms = 24 * 60 * 60 * 1000
        for offset, state, reason in (
            (-day_ms, "disabled", "previous_day"),
            (-2, "no_trade", "today_recent"),
            (-1, "filled", "today_latest"),
        ):
            await repository.record_auto_entry_decision(SimpleNamespace(
                generated_at_ms=NOW + offset,
                state=state,
                scanner_eligible_pairs=3,
                pairs_evaluated=2,
                selected_pair=None,
                selected_strategy="trend_pullback" if state == "filled" else None,
                selection_status=None,
                gemini_assessments=[],
                python_validations=[],
                rejection_reasons=[reason],
                paper_execution=None,
            ))

        selects = []

        def count_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith("SELECT"):
                selects.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_selects)
        try:
            analytics = await repository.get_auto_entry_decision_analytics(
                now_ms=NOW + 10,
                timezone_name="Asia/Tokyo",
                sample_limit=2,
            )
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_selects)

        assert len(selects) == 11
        assert analytics["all_time"]["total_decisions"] == 3
        assert analytics["all_time"]["state_counts"] == {
            "disabled": 1,
            "filled": 1,
            "no_trade": 1,
        }
        assert analytics["all_time"]["rejection_reason_sampled_decisions"] == 2
        assert analytics["all_time"]["rejection_reason_counts_complete"] is False
        assert analytics["today"]["total_decisions"] == 2
        assert analytics["today"]["state_counts"] == {
            "filled": 1,
            "no_trade": 1,
        }
        assert analytics["today"]["selected_strategy_counts"] == {
            "trend_pullback": 1,
        }
        assert analytics["today"]["rejection_reason_sampled_decisions"] == 2
        assert analytics["today"]["rejection_reason_counts_complete"] is True
        assert analytics["today"]["rejection_reason_counts"] == [
            {"reason": "today_latest", "count": 1},
            {"reason": "today_recent", "count": 1},
        ]
    finally:
        await repository.close()
