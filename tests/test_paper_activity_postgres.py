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
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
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

        assert len(selects) == 10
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


@pytest.mark.asyncio
async def test_postgres_shadow_analytics_combines_overall_and_stage_aggregates():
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
        await repository.record_auto_entry_decision(SimpleNamespace(
            generated_at_ms=NOW,
            state="no_trade",
            scanner_eligible_pairs=1,
            pairs_evaluated=1,
            selected_pair=None,
            selected_strategy=None,
            selection_status=None,
            gemini_assessments=[],
            python_validations=[],
            rejection_reasons=["python_validation_failed"],
            paper_execution=None,
            shadow_candidates=[{
                "pair": "btc_jpy",
                "strategy": "trend_pullback",
                "blocked_stage": "python",
                "rejection_reasons": ["python_validation_failed"],
                "entry_price_jpy": "100",
                "fee_bps_per_side": "12",
                "slippage_bps_per_side": "5",
                "spread_cost_bps": "10",
                "reference_notional_jpy": "10000",
            }],
        ))

        analytics_selects = []

        def count_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                analytics_selects.append(statement)

        event.listen(
            repository.engine.sync_engine,
            "before_cursor_execute",
            count_selects,
        )
        try:
            analytics = await repository.get_shadow_trade_analytics(
                now_ms=NOW + 1,
                sample_limit=10,
            )
        finally:
            event.remove(
                repository.engine.sync_engine,
                "before_cursor_execute",
                count_selects,
            )

        assert len(analytics_selects) == 3
        for scope_name in ("all_time", "last_7d"):
            scope = analytics[scope_name]
            assert scope["total_candidates"] == 1
            assert scope["tracking_candidates"] == 1
            assert scope["by_stage"] == [{
                "blocked_stage": "python",
                "total_candidates": 1,
                "tracking_candidates": 1,
                "horizons": {
                    "1h": {
                        "resolved": 0,
                        "profitable": 0,
                        "loss": 0,
                        "win_rate_pct": None,
                    },
                    "4h": {
                        "resolved": 0,
                        "profitable": 0,
                        "loss": 0,
                        "win_rate_pct": None,
                    },
                    "24h": {
                        "resolved": 0,
                        "profitable": 0,
                        "loss": 0,
                        "win_rate_pct": None,
                    },
                },
            }]
        assert analytics["reason_sample"]["sampled_candidates"] == 1
        assert analytics["reason_sample"]["complete"] is True
    finally:
        await repository.close()
