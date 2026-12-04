from decimal import Decimal

import pytest

from sanny_crypto.paper.autonomy import PaperAutoEntryService
from sanny_crypto.paper.models import PaperAutoEntryCycleResponse, PaperExecutionOutcome
from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository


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
        serialized = str(row)
        assert "must_not_be_persisted" not in serialized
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
