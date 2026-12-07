from decimal import Decimal

import pytest

from sanny_crypto.paper.autonomy import PaperAutoEntryService
from sanny_crypto.paper.models import PaperAutoEntryCycleResponse, PaperExecutionOutcome
from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository
from sanny_crypto.risk.models import RiskEvaluationResponse


NOW = 1_800_000_000_000


@pytest.mark.asyncio
async def test_decision_audit_persists_bounded_gemini_python_and_rejection_evidence():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        response = PaperAutoEntryCycleResponse(
            state="no_trade",
            generated_at_ms=NOW,
            scanner_eligible_pairs=3,
            pairs_evaluated=2,
            gemini_assessments=[{
                "pair": "btc_jpy",
                "market_bias": "bullish",
                "trend_state": "uptrend",
                "momentum_state": "positive",
                "volatility_risk": "moderate",
                "liquidity_risk": "low",
                "news_risk": "low",
                "abstain": False,
                "thesis": "Positive structure, but Python confirmation did not pass.",
                "observations": ["1m and 5m are aligned."],
                "risk_flags": [],
                "data_gaps": [],
                "raw_provider_response": "must_not_be_persisted",
                "api_key": "must_not_be_persisted",
            }],
            python_validations=[{
                "pair": "btc_jpy",
                "state": "rejected",
                "news_guard_state": "clear",
                "passing_strategies": [],
                "rejection_reasons": ["1min_ema_alignment_not_bullish"],
                "provider_body": "must_not_be_persisted",
            }],
            rejection_reasons=["python_strategy_validation_failed:btc_jpy"],
        )

        audit_id = await repository.record_auto_entry_decision(response)
        rows = await repository.list_recent_auto_entry_decisions(limit=10)

        assert len(audit_id) == 32
        assert len(rows) == 1
        row = rows[0]
        assert row["audit_id"] == audit_id
        assert row["state"] == "no_trade"
        assert row["scanner_eligible_pairs"] == 3
        assert row["gemini_assessments_json"][0]["market_bias"] == "bullish"
        assert row["python_validations_json"][0]["rejection_reasons"] == [
            "1min_ema_alignment_not_bullish"
        ]
        assert row["rejection_reasons_json"] == [
            "python_strategy_validation_failed:btc_jpy"
        ]
        summary = row["decision_summary_json"]
        assert summary["version"] == 1
        assert summary["pairs"] == [{
            "pair": "btc_jpy",
            "ai": {
                "market_bias": "bullish",
                "trend_state": "uptrend",
                "momentum_state": "positive",
                "volatility_risk": "moderate",
                "liquidity_risk": "low",
                "news_risk": "low",
                "abstain": False,
            },
            "python": {
                "state": "rejected",
                "news_guard_state": "clear",
                "passing_strategies": [],
                "rejection_reasons": ["1min_ema_alignment_not_bullish"],
            },
            "rejection_reasons": [
                "python_strategy_validation_failed:btc_jpy"
            ],
        }]
        assert "thesis" not in str(summary)
        assert "observations" not in str(summary)
        serialized = str(row)
        assert "must_not_be_persisted" not in serialized
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_decision_detail_returns_original_complete_evidence_and_rejects_invalid_ids():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        response = PaperAutoEntryCycleResponse(
            state="no_trade",
            generated_at_ms=NOW,
            scanner_eligible_pairs=1,
            pairs_evaluated=1,
            gemini_assessments=[{
                "pair": "btc_jpy",
                "market_bias": "bullish",
                "thesis": "Full private thesis remains available on demand.",
                "observations": ["observation one", "observation two"],
            }],
            python_validations=[{
                "pair": "btc_jpy",
                "state": "rejected",
                "rejection_reasons": ["confirmation_missing"],
            }],
            rejection_reasons=["python_strategy_validation_failed:btc_jpy"],
        )
        audit_id = await repository.record_auto_entry_decision(response)

        detail = await repository.get_auto_entry_decision_detail(audit_id)
        assert detail["audit_id"] == audit_id
        assert detail["gemini_assessments_json"][0]["thesis"] == (
            "Full private thesis remains available on demand."
        )
        assert detail["python_validations_json"][0]["rejection_reasons"] == [
            "confirmation_missing"
        ]
        assert await repository.get_auto_entry_decision_detail("f" * 32) is None
        with pytest.raises(ValueError, match="32-character lowercase hex"):
            await repository.get_auto_entry_decision_detail("not-an-id")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_auto_entry_cycle_attaches_private_audit_id_even_when_disabled():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        service = PaperAutoEntryService(
            catalog_client=object(),
            market_client=object(),
            scanner_engine=object(),
            selection_service=object(),
            paper_execution_service=object(),
            gemini_interpreter=None,
            backtest_service=object(),
            strategy_research_service=object(),
            enabled=False,
            audit_repository=repository,
        )

        response = await service.run_cycle(now_ms=NOW)
        rows = await repository.list_recent_auto_entry_decisions(limit=10)

        assert response.state == "disabled"
        assert response.decision_audit_id is not None
        assert len(rows) == 1
        assert rows[0]["audit_id"] == response.decision_audit_id
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_decision_audit_limit_is_validated():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        with pytest.raises(ValueError, match="between 1 and 500"):
            await repository.list_recent_auto_entry_decisions(limit=0)
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_decision_audit_persists_stable_paper_order_and_fill_references():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        order, created = await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("12"),
            idempotency_key="audit-attribution-buy",
            now_ms=NOW + 1,
        )
        assert created is True
        portfolio = await repository.get_portfolio_snapshot(limit=10)
        assert len(portfolio.recent_fills) == 1
        fill = portfolio.recent_fills[0]

        response = PaperAutoEntryCycleResponse(
            state="filled",
            generated_at_ms=NOW + 1,
            scanner_eligible_pairs=1,
            pairs_evaluated=1,
            selected_pair="btc_jpy",
            selected_strategy="trend_pullback",
            selection_status="selected",
            paper_execution=PaperExecutionOutcome(
                state="filled",
                pair="btc_jpy",
                strategy="trend_pullback",
                generated_at_ms=NOW + 1,
                order=order,
            ),
        )

        audit_id = await repository.record_auto_entry_decision(response)
        rows = await repository.list_recent_auto_entry_decisions(limit=10)

        assert len(rows) == 1
        row = rows[0]
        assert row["audit_id"] == audit_id
        assert row["state"] == "filled"
        assert row["execution_summary_json"]["paper_order_id"] == order.order_id
        assert row["execution_summary_json"]["paper_fill_id"] == fill.fill_id
        assert row["execution_summary_json"]["pair"] == "btc_jpy"
        assert row["execution_summary_json"]["strategy"] == "trend_pullback"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_private_decision_analytics_reconcile_daily_all_time_and_ledger_outcomes():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW - 1,
        )
        order, created = await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("10"),
            idempotency_key="analytics-buy",
            now_ms=NOW,
        )
        assert created is True
        filled = PaperAutoEntryCycleResponse(
            state="filled",
            generated_at_ms=NOW,
            scanner_eligible_pairs=3,
            pairs_evaluated=2,
            selected_pair="btc_jpy",
            selected_strategy="trend_pullback",
            selection_status="selected",
            paper_execution=PaperExecutionOutcome(
                state="filled",
                pair="btc_jpy",
                strategy="trend_pullback",
                generated_at_ms=NOW,
                order=order,
            ),
        )
        await repository.record_auto_entry_decision(filled)
        await repository.record_auto_entry_decision(
            PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=NOW + 1,
                scanner_eligible_pairs=2,
                pairs_evaluated=1,
                rejection_reasons=["gemini_market_context_not_suitable_for_long_spot:eth_jpy"],
            )
        )
        await repository.record_auto_entry_decision(
            PaperAutoEntryCycleResponse(
                state="blocked",
                generated_at_ms=NOW + 2,
                scanner_eligible_pairs=1,
                pairs_evaluated=1,
                selected_pair="xrp_jpy",
                selected_strategy="confirmed_breakout",
                selection_status="selected",
                rejection_reasons=["portfolio_daily_loss_lock"],
            )
        )
        await repository.record_auto_entry_decision(
            PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=NOW - 2 * 86_400_000,
                scanner_eligible_pairs=1,
                pairs_evaluated=0,
                rejection_reasons=["historical_no_trade_reason"],
            )
        )

        _, sell_created = await repository.record_fill(
            pair="btc_jpy",
            side="sell",
            quantity=Decimal("0.001"),
            price=Decimal("9500000"),
            fee_jpy=Decimal("9.5"),
            idempotency_key="analytics-sell",
            now_ms=NOW + 3,
        )
        assert sell_created is True

        analytics = await repository.get_auto_entry_decision_analytics(
            now_ms=NOW + 4,
            timezone_name="Asia/Tokyo",
            sample_limit=10,
        )

        all_time = analytics["all_time"]
        today = analytics["today"]
        assert all_time["total_decisions"] == 4
        assert all_time["state_counts"] == {
            "filled": 1,
            "no_trade": 2,
            "blocked": 1,
        }
        assert all_time["no_trade_count"] == 2
        assert all_time["no_trade_rate_pct"] == Decimal("50")
        assert all_time["filled_decisions_count"] == 1
        assert all_time["order_linked_decisions_count"] == 1
        assert all_time["fill_linked_decisions_count"] == 1
        assert all_time["unlinked_filled_decisions_count"] == 0
        assert all_time["fill_conversion_rate_pct"] == Decimal("25")
        assert all_time["selected_strategy_counts"] == {
            "confirmed_breakout": 1,
            "trend_pullback": 1,
        }
        assert all_time["scanner_eligible_pair_evaluations"] == 7
        assert all_time["evaluated_pair_total"] == 4
        assert all_time["rejection_reason_counts_complete"] is True
        assert {item["reason"] for item in all_time["rejection_reason_counts"]} == {
            "gemini_market_context_not_suitable_for_long_spot:eth_jpy",
            "portfolio_daily_loss_lock",
            "historical_no_trade_reason",
        }

        assert today["total_decisions"] == 3
        assert today["state_counts"] == {
            "filled": 1,
            "no_trade": 1,
            "blocked": 1,
        }
        assert today["no_trade_rate_pct"] == Decimal(100) / Decimal(3)
        assert today["fill_conversion_rate_pct"] == Decimal(100) / Decimal(3)
        assert today["rejection_reason_counts_complete"] is True
        assert "historical_no_trade_reason" not in {
            item["reason"] for item in today["rejection_reason_counts"]
        }

        realized = analytics["realized_ledger_outcomes"]
        assert realized["attribution_scope"] == "account_level_only"
        assert realized["individual_decision_attribution_available"] is False
        assert Decimal(realized["realized_pnl_jpy"]) == Decimal("-519.5")
        assert realized["realized_exit_count"] == 1
        assert realized["winning_exits"] == 0
        assert realized["losing_exits"] == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_private_decision_analytics_bounds_rejection_reason_sampling():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW - 1,
        )
        for index in range(3):
            await repository.record_auto_entry_decision(
                PaperAutoEntryCycleResponse(
                    state="no_trade",
                    generated_at_ms=NOW + index,
                    scanner_eligible_pairs=1,
                    pairs_evaluated=1,
                    rejection_reasons=[f"reason_{index}"],
                )
            )

        analytics = await repository.get_auto_entry_decision_analytics(
            now_ms=NOW + 4,
            sample_limit=2,
        )
        all_time = analytics["all_time"]

        assert all_time["total_decisions"] == 3
        assert all_time["no_trade_count"] == 3
        assert all_time["rejection_reason_sample_limit"] == 2
        assert all_time["rejection_reason_sampled_decisions"] == 2
        assert all_time["rejection_reason_counts_complete"] is False
        assert len(all_time["rejection_reason_counts"]) == 2
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_private_decision_analytics_rejects_invalid_timezone_and_sample_limit():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        with pytest.raises(ValueError, match="sample limit"):
            await repository.get_auto_entry_decision_analytics(
                now_ms=NOW,
                sample_limit=0,
            )
        with pytest.raises(ValueError, match="timezone"):
            await repository.get_auto_entry_decision_analytics(
                now_ms=NOW,
                timezone_name="Not/A_Real_Zone",
            )
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_execution_audit_persists_numeric_risk_gate_explanation():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        risk = RiskEvaluationResponse(
            pair="btc_jpy",
            state="blocked",
            evaluation_timestamp_ms=NOW,
            kill_switch_enabled=False,
            pair_exchange_status="NORMAL",
            taker_fee_bps_per_side=Decimal("12"),
            estimated_round_trip_cost_bps=Decimal("44"),
            risk_budget_jpy=Decimal("500"),
            daily_loss_remaining_jpy=Decimal("2000"),
            maximum_position_notional_jpy=Decimal("20000"),
            approved_quantity=Decimal("0"),
            approved_notional_jpy=Decimal("0"),
            estimated_stop_loss_including_costs_jpy=Decimal("0"),
            estimated_total_cost_jpy=Decimal("44"),
            estimated_risk_pct_of_equity=Decimal("0.5"),
            gross_reward_risk_ratio=Decimal("1.2"),
            rejection_reasons=["portfolio_daily_loss_lock"],
        )
        response = PaperAutoEntryCycleResponse(
            state="blocked",
            generated_at_ms=NOW,
            scanner_eligible_pairs=1,
            pairs_evaluated=1,
            selected_pair="btc_jpy",
            selected_strategy="trend_pullback",
            selection_status="selected",
            paper_execution=PaperExecutionOutcome(
                state="blocked",
                pair="btc_jpy",
                strategy="trend_pullback",
                generated_at_ms=NOW,
                risk_evaluation=risk,
                rejection_reasons=["portfolio_daily_loss_lock"],
            ),
            rejection_reasons=["portfolio_daily_loss_lock"],
        )

        await repository.record_auto_entry_decision(response)
        rows = await repository.list_recent_auto_entry_decisions(limit=10)
        summary = rows[0]["execution_summary_json"]["risk_summary_json"]

        assert summary["rejection_reasons"] == ["portfolio_daily_loss_lock"]
        assert Decimal(summary["risk_budget_jpy"]) == Decimal("500")
        assert Decimal(summary["maximum_position_notional_jpy"]) == Decimal("20000")
        assert Decimal(summary["daily_loss_remaining_jpy"]) == Decimal("2000")
        assert Decimal(summary["estimated_round_trip_cost_bps"]) == Decimal("44")
        assert Decimal(summary["estimated_risk_pct_of_equity"]) == Decimal("0.5")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paginated_decision_page_uses_compact_projection_and_legacy_fallback():
    from sqlalchemy import update
    from sanny_crypto.paper.storage import paper_entry_decision_audits

    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        response = PaperAutoEntryCycleResponse(
            state="no_trade",
            generated_at_ms=NOW,
            scanner_eligible_pairs=2,
            pairs_evaluated=1,
            gemini_assessments=[{
                "pair": "btc_jpy",
                "market_bias": "bullish",
                "thesis": "Long private thesis that must not be in the list payload.",
                "observations": ["private observation"],
                "risk_flags": ["private detailed risk flag"],
            }],
            python_validations=[{
                "pair": "btc_jpy",
                "state": "rejected",
                "rejection_reasons": ["confirmation_missing"],
            }],
            rejection_reasons=["python_strategy_validation_failed:btc_jpy"],
        )
        audit_id = await repository.record_auto_entry_decision(response)

        page = await repository.list_auto_entry_decision_page(limit=20)
        listed = page["decisions"][0]
        assert listed["audit_id"] == audit_id
        assert listed["gemini_assessments_json"][0]["market_bias"] == "bullish"
        assert "thesis" not in listed["gemini_assessments_json"][0]
        assert "observations" not in listed["gemini_assessments_json"][0]
        assert listed["python_validations_json"][0]["state"] == "rejected"
        assert "Long private thesis" not in str(listed)
        assert "private observation" not in str(listed)
        assert listed["decision_summary_json"]["version"] == 1
        import json

        full_detail = await repository.get_auto_entry_decision_detail(audit_id)
        compact_bytes = len(json.dumps(listed, default=str, separators=(",", ":")).encode())
        detail_bytes = len(json.dumps(full_detail, default=str, separators=(",", ":")).encode())
        assert compact_bytes < detail_bytes

        # Simulate a historical row created before the nullable summary column.
        async with repository.engine.begin() as connection:
            await connection.execute(
                update(paper_entry_decision_audits)
                .where(paper_entry_decision_audits.c.audit_id == audit_id)
                .values(decision_summary_json=None)
            )
        legacy_page = await repository.list_auto_entry_decision_page(limit=20)
        legacy = legacy_page["decisions"][0]
        assert legacy["audit_id"] == audit_id
        assert legacy["gemini_assessments_json"][0]["market_bias"] == "bullish"
        assert "thesis" not in legacy["gemini_assessments_json"][0]
        assert "Long private thesis" not in str(legacy)
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_decision_summary_column_migration_is_idempotent_on_sqlite():
    assert SQLAlchemyPaperLedgerRepository._pair_from_decision_reason(
        "market_snapshot_unavailable:eth_jpy:missing_closed_candle_history"
    ) == "eth_jpy"

    from sqlalchemy import inspect

    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW + 1,
        )
        async with repository.engine.connect() as connection:
            columns = await connection.run_sync(
                lambda sync_connection: {
                    item["name"]
                    for item in inspect(sync_connection).get_columns(
                        "paper_entry_decision_audits"
                    )
                }
            )
        assert "decision_summary_json" in columns
    finally:
        await repository.close()
