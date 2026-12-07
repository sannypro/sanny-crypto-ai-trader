from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import event, inspect as sqlalchemy_inspect, text

from sanny_crypto.paper.storage import (
    InsufficientPaperCashError,
    InsufficientPaperPositionError,
    SQLAlchemyPaperLedgerRepository,
    paper_position_lots,
)

NOW = 1_800_000_000_000


@pytest.mark.asyncio
async def test_auto_entry_decision_keyset_pagination_is_stable_and_has_no_overlap():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        async def record(generated_at_ms):
            return await repository.record_auto_entry_decision(SimpleNamespace(
                generated_at_ms=generated_at_ms,
                state="no_trade",
                scanner_eligible_pairs=2,
                pairs_evaluated=1,
                selected_pair=None,
                selected_strategy=None,
                selection_status=None,
                gemini_assessments=[],
                python_validations=[],
                rejection_reasons=[],
                paper_execution=None,
                shadow_candidates=[],
            ))

        recorded_ids = [
            await record(NOW),
            await record(NOW),
            await record(NOW - 1),
        ]
        first = await repository.list_auto_entry_decision_page(limit=2)
        assert len(first["decisions"]) == 2
        assert first["has_more"] is True
        assert first["next_cursor"] == {
            "generated_at_ms": first["decisions"][-1]["generated_at_ms"],
            "audit_id": first["decisions"][-1]["audit_id"],
        }
        assert [row["audit_id"] for row in first["decisions"]] == sorted(
            recorded_ids[:2], reverse=True,
        )

        second = await repository.list_auto_entry_decision_page(
            limit=2,
            before_generated_at_ms=first["next_cursor"]["generated_at_ms"],
            before_audit_id=first["next_cursor"]["audit_id"],
        )
        assert [row["audit_id"] for row in second["decisions"]] == [recorded_ids[2]]
        assert second["has_more"] is False
        assert second["next_cursor"] is None
        assert not set(row["audit_id"] for row in first["decisions"]) & set(
            row["audit_id"] for row in second["decisions"]
        )
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_auto_entry_decision_keyset_pagination_rejects_partial_or_invalid_cursor():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        with pytest.raises(ValueError, match="supplied together"):
            await repository.list_auto_entry_decision_page(
                limit=20, before_generated_at_ms=NOW,
            )
        with pytest.raises(ValueError, match="32-character lowercase hex"):
            await repository.list_auto_entry_decision_page(
                limit=20, before_generated_at_ms=NOW, before_audit_id="not-a-valid-id",
            )
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_scheduler_job_supports_shorter_recovery_timeout_for_long_backfill():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        interval_ms = 6 * 60 * 60 * 1000
        stale_timeout_ms = 30 * 60 * 1000
        job_name = "candle-backfill-eth-jpy"

        assert await repository.claim_scheduler_job(
            job_name=job_name, now_ms=NOW, interval_ms=interval_ms,
            stale_timeout_ms=stale_timeout_ms,
        ) is True
        assert await repository.claim_scheduler_job(
            job_name=job_name,
            now_ms=NOW + stale_timeout_ms - 1,
            interval_ms=interval_ms,
            stale_timeout_ms=stale_timeout_ms,
        ) is False
        assert await repository.claim_scheduler_job(
            job_name=job_name,
            now_ms=NOW + stale_timeout_ms + 1,
            interval_ms=interval_ms,
            stale_timeout_ms=stale_timeout_ms,
        ) is True
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_scheduler_job_reclaims_abandoned_running_claim_but_throttles_completed_failure():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        interval_ms = 6 * 60 * 60 * 1000
        stale_after_ms = 60 * 60 * 1000
        job_name = "candle-backfill-btc-jpy"

        assert await repository.claim_scheduler_job(
            job_name=job_name, now_ms=NOW, interval_ms=interval_ms,
        ) is True
        assert await repository.claim_scheduler_job(
            job_name=job_name,
            now_ms=NOW + stale_after_ms - 1,
            interval_ms=interval_ms,
        ) is False
        reclaimed_at = NOW + stale_after_ms + 1
        assert await repository.claim_scheduler_job(
            job_name=job_name, now_ms=reclaimed_at, interval_ms=interval_ms,
        ) is True

        status = await repository.get_scheduler_job_status(job_name=job_name)
        assert status["last_started_at_ms"] == reclaimed_at
        assert status["last_state"] == "running"
        assert status["last_error"] == "reclaimed abandoned running job after stale timeout"

        completed_at = reclaimed_at + 1_000
        await repository.complete_scheduler_job(
            job_name=job_name,
            now_ms=completed_at,
            success=False,
            state="error",
            error="temporary exchange failure",
        )
        assert await repository.claim_scheduler_job(
            job_name=job_name,
            now_ms=completed_at + 2 * 60 * 60 * 1000,
            interval_ms=interval_ms,
        ) is False
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_ledger_initializes_virtual_cash_once():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        first = await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        second = await repository.initialize(
            initial_cash_jpy=Decimal("250000"), quote_currency="JPY", now_ms=NOW + 10,
        )
        snapshot = await repository.get_portfolio_snapshot()

        assert first.initial_cash_jpy == Decimal("100000")
        assert second.initial_cash_jpy == Decimal("100000")
        assert snapshot.account.cash_balance_jpy == Decimal("100000")
        assert len(snapshot.recent_ledger_entries) == 1
        assert snapshot.recent_ledger_entries[0].entry_type == "initial_deposit"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_portfolio_snapshot_joins_open_positions_and_controls_in_one_query():
    from sqlalchemy import event

    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW)
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="portfolio-controlled-position", now_ms=NOW + 1,
            position_rules={
                "stop_price_jpy": Decimal("9000000"),
                "target_price_jpy": Decimal("12000000"),
                "trailing_stop_bps": Decimal("250"),
                "high_watermark_price_jpy": Decimal("10000000"),
                "unit_amount": Decimal("0.0001"),
                "minimum_amount": Decimal("0.0001"),
            },
        )
        await repository.record_fill(
            pair="eth_jpy", side="buy", quantity=Decimal("0.01"),
            price=Decimal("100000"), fee_jpy=Decimal("1"),
            idempotency_key="portfolio-uncontrolled-position", now_ms=NOW + 2,
        )
        statements = []
        def count_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                statements.append(statement)
        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_selects)
        try:
            snapshot = await repository.get_portfolio_snapshot(limit=20)
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_selects)
        assert len(statements) == 5
        assert "LEFT OUTER JOIN paper_position_controls" in statements[1]
        assert [position.pair for position in snapshot.open_positions] == ["btc_jpy", "eth_jpy"]
        controlled, uncontrolled = snapshot.open_positions
        assert controlled.controls_active is True
        assert controlled.stop_price_jpy == Decimal("9000000")
        assert controlled.target_price_jpy == Decimal("12000000")
        assert controlled.trailing_stop_bps == Decimal("250")
        assert controlled.unit_amount == Decimal("0.0001")
        assert uncontrolled.controls_active is False
        assert uncontrolled.stop_price_jpy is None
        assert uncontrolled.target_price_jpy is None
        assert snapshot.account.cash_balance_jpy == Decimal("88989")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_buy_and_sell_update_cash_position_and_realized_pnl_atomically():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        buy, created = await repository.record_fill(
            pair="BTC_JPY", side="buy", quantity=Decimal("0.005"),
            price=Decimal("10000000"), fee_jpy=Decimal("50"),
            idempotency_key="buy-001", now_ms=NOW + 1,
        )
        assert created is True
        assert buy.status == "filled"

        sell, created = await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("0.002"),
            price=Decimal("10500000"), fee_jpy=Decimal("21"),
            idempotency_key="sell-001", now_ms=NOW + 2,
        )
        assert created is True
        snapshot = await repository.get_portfolio_snapshot()

        assert snapshot.account.cash_balance_jpy == Decimal("70929")
        assert len(snapshot.open_positions) == 1
        position = snapshot.open_positions[0]
        assert position.quantity == Decimal("0.003")
        assert position.average_entry_price == Decimal("10010000")
        assert position.cost_basis_jpy == Decimal("30030")
        assert position.realized_pnl_jpy == Decimal("959")
        assert len(snapshot.recent_orders) == 2
        assert len(snapshot.recent_fills) == 2
        assert sell.filled_quantity == Decimal("0.002")
        summary = await repository.get_performance_ledger_summary()
        assert summary["strategy_realized_outcomes"] == []
        assert summary["unattributed_exit_count"] == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_fill_idempotency_prevents_duplicate_cash_and_position_changes():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        first, first_created = await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="same-request", now_ms=NOW + 1,
        )
        second, second_created = await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="same-request", now_ms=NOW + 2,
        )
        snapshot = await repository.get_portfolio_snapshot()

        assert first_created is True
        assert second_created is False
        assert first.order_id == second.order_id
        assert snapshot.account.cash_balance_jpy == Decimal("89990")
        assert snapshot.open_positions[0].quantity == Decimal("0.001")
        assert len(snapshot.recent_orders) == 1
        assert len(snapshot.recent_fills) == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_ledger_rejects_insufficient_cash_and_overselling_without_partial_writes():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("1000"), quote_currency="JPY", now_ms=NOW,
        )
        with pytest.raises(InsufficientPaperCashError):
            await repository.record_fill(
                pair="btc_jpy", side="buy", quantity=Decimal("1"),
                price=Decimal("10000"), fee_jpy=Decimal("1"),
                idempotency_key="too-expensive", now_ms=NOW + 1,
            )
        with pytest.raises(InsufficientPaperPositionError):
            await repository.record_fill(
                pair="btc_jpy", side="sell", quantity=Decimal("0.1"),
                price=Decimal("10000"), fee_jpy=Decimal("1"),
                idempotency_key="no-position", now_ms=NOW + 2,
            )

        snapshot = await repository.get_portfolio_snapshot()
        assert snapshot.account.cash_balance_jpy == Decimal("1000")
        assert snapshot.open_positions == []
        assert snapshot.recent_orders == []
        assert snapshot.recent_fills == []
        assert len(snapshot.recent_ledger_entries) == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_ledger_rejects_idempotency_key_reuse_for_different_fill():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="immutable-key", now_ms=NOW + 1,
        )
        with pytest.raises(ValueError, match="different paper fill"):
            await repository.record_fill(
                pair="btc_jpy", side="buy", quantity=Decimal("0.002"),
                price=Decimal("10000000"), fee_jpy=Decimal("20"),
                idempotency_key="immutable-key", now_ms=NOW + 2,
            )
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_paper_risk_snapshot_uses_persistent_session_baseline_and_marked_equity():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        from sqlalchemy import event

        baseline_statements = []

        def count_baseline(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                baseline_statements.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_baseline)
        try:
            baseline = await repository.get_risk_snapshot(mark_prices_jpy={}, now_ms=NOW)
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_baseline)
        assert len(baseline_statements) == 4
        assert "paper_accounts.cash_balance_jpy" in baseline_statements[0]
        assert "paper_positions.pair" in baseline_statements[0]
        assert "FOR UPDATE" not in baseline_statements[0].upper()
        assert baseline.equity_jpy == Decimal("100000")
        assert baseline.day_start_equity_jpy == Decimal("100000")
        assert baseline.daily_pnl_jpy == 0

        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="risk-mark-buy", now_ms=NOW + 1,
        )
        marked_statements = []

        def count_marked(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                marked_statements.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_marked)
        try:
            marked = await repository.get_risk_snapshot(
                mark_prices_jpy={"btc_jpy": Decimal("9000000")},
                now_ms=NOW + 2,
            )
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_marked)
        assert len(marked_statements) == 4
        assert "paper_positions.quantity" in marked_statements[0]
        assert marked.available_cash_jpy == Decimal("89990")
        assert marked.current_open_exposure_jpy == Decimal("9000")
        assert marked.equity_jpy == Decimal("98990")
        assert marked.day_start_equity_jpy == Decimal("100000")
        assert marked.daily_pnl_jpy == Decimal("-1010")
        assert marked.trades_today == 1
        assert marked.open_position_pairs == ["btc_jpy"]
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_risk_snapshot_records_realized_loss_and_post_loss_cooldown_state():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        await repository.get_risk_snapshot(mark_prices_jpy={}, now_ms=NOW)
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="loss-buy", now_ms=NOW + 1,
        )
        await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("0.001"),
            price=Decimal("9000000"), fee_jpy=Decimal("9"),
            idempotency_key="loss-sell", now_ms=NOW + 2,
        )
        snapshot = await repository.get_risk_snapshot(
            mark_prices_jpy={}, now_ms=NOW + 3,
        )
        assert snapshot.open_position_pairs == []
        assert snapshot.consecutive_losses == 1
        assert snapshot.last_loss_at_ms == NOW + 2
        assert snapshot.trades_today == 2
        assert snapshot.daily_pnl_jpy == Decimal("-1019")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_position_management_reads_positions_and_controls_in_one_query():
    from sqlalchemy import event

    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("10"),
            idempotency_key="management-with-controls",
            now_ms=NOW + 1,
            position_rules={
                "stop_price_jpy": Decimal("9000000"),
                "target_price_jpy": Decimal("12000000"),
                "trailing_stop_bps": Decimal("250"),
                "high_watermark_price_jpy": Decimal("10000000"),
                "unit_amount": Decimal("0.0001"),
                "minimum_amount": Decimal("0.0001"),
            },
        )
        await repository.record_fill(
            pair="eth_jpy",
            side="buy",
            quantity=Decimal("0.01"),
            price=Decimal("100000"),
            fee_jpy=Decimal("1"),
            idempotency_key="management-without-controls",
            now_ms=NOW + 2,
        )

        statements = []

        def count_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                statements.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_selects)
        try:
            positions = await repository.get_open_positions_for_management()
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_selects)

        assert len(statements) == 1
        assert "LEFT OUTER JOIN paper_position_controls" in statements[0]
        assert [position.pair for position in positions] == ["btc_jpy", "eth_jpy"]
        controlled = positions[0]
        assert controlled.controls_active is True
        assert controlled.stop_price_jpy == Decimal("9000000")
        assert controlled.target_price_jpy == Decimal("12000000")
        assert controlled.trailing_stop_bps == Decimal("250")
        assert controlled.unit_amount == Decimal("0.0001")
        uncontrolled = positions[1]
        assert uncontrolled.controls_active is False
        assert uncontrolled.stop_price_jpy is None
        assert uncontrolled.target_price_jpy is None
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_ledger_can_lookup_order_by_idempotency_key():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        assert await repository.get_order_by_idempotency_key("not-found") is None
        order, created = await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="ledger-lookup", now_ms=NOW + 1,
            metadata_json={"strategy": "trend_pullback"},
        )
        fetched = await repository.get_order_by_idempotency_key("ledger-lookup")
        assert created is True
        assert fetched is not None
        assert fetched.order_id == order.order_id
        assert fetched.metadata["strategy"] == "trend_pullback"
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_profitable_realized_exit_clears_consecutive_loss_cooldown_timestamp():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        await repository.get_risk_snapshot(mark_prices_jpy={}, now_ms=NOW)
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="streak-loss-buy", now_ms=NOW + 1,
        )
        await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("0.001"),
            price=Decimal("9000000"), fee_jpy=Decimal("9"),
            idempotency_key="streak-loss-sell", now_ms=NOW + 2,
        )
        losing_snapshot = await repository.get_risk_snapshot(
            mark_prices_jpy={}, now_ms=NOW + 3,
        )
        assert losing_snapshot.consecutive_losses == 1
        assert losing_snapshot.last_loss_at_ms == NOW + 2

        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="streak-win-buy", now_ms=NOW + 4,
        )
        await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("0.001"),
            price=Decimal("11000000"), fee_jpy=Decimal("11"),
            idempotency_key="streak-win-sell", now_ms=NOW + 5,
        )
        winning_snapshot = await repository.get_risk_snapshot(
            mark_prices_jpy={}, now_ms=NOW + 6,
        )
        assert winning_snapshot.consecutive_losses == 0
        assert winning_snapshot.last_loss_at_ms is None
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_decision_audit_persists_only_gemini_model_and_fallback_metadata():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        response = SimpleNamespace(
            generated_at_ms=NOW + 1,
            state="no_trade",
            scanner_eligible_pairs=3,
            pairs_evaluated=1,
            selected_pair=None,
            selected_strategy=None,
            selection_status=None,
            gemini_assessments=[{
                "pair": "btc_jpy",
                "market_bias": "neutral",
                "trend_state": "range",
                "momentum_state": "mixed",
                "volatility_risk": "moderate",
                "liquidity_risk": "low",
                "news_risk": "low",
                "abstain": True,
                "model_used": "gemini-3.5-flash-lite",
                "fallback_used": True,
                "raw_response": "MUST_NOT_BE_STORED",
            }],
            python_validations=[],
            rejection_reasons=["gemini_market_context_not_suitable_for_long_spot:btc_jpy"],
            paper_execution=None,
        )

        audit_id = await repository.record_auto_entry_decision(response)
        rows = await repository.list_recent_auto_entry_decisions(limit=5)
        stored = next(row for row in rows if row["audit_id"] == audit_id)

        assert stored["gemini_assessments_json"] == [{
            "pair": "btc_jpy",
            "market_bias": "neutral",
            "trend_state": "range",
            "momentum_state": "mixed",
            "volatility_risk": "moderate",
            "liquidity_risk": "low",
            "news_risk": "low",
            "abstain": True,
            "model_used": "gemini-3.5-flash-lite",
            "fallback_used": True,
        }]
        assert "MUST_NOT_BE_STORED" not in repr(stored)
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_decision_analytics_counts_primary_and_fallback_models_from_bounded_audit_sample():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        for offset, model_name, fallback_used in (
            (1, "gemini-3.8-flash", False),
            (2, "gemini-3.5-flash-lite", True),
        ):
            response = SimpleNamespace(
                generated_at_ms=NOW + offset,
                state="no_trade",
                scanner_eligible_pairs=3,
                pairs_evaluated=1,
                selected_pair=None,
                selected_strategy=None,
                selection_status=None,
                gemini_assessments=[{
                    "pair": "btc_jpy",
                    "market_bias": "neutral",
                    "trend_state": "range",
                    "momentum_state": "mixed",
                    "volatility_risk": "moderate",
                    "liquidity_risk": "low",
                    "news_risk": "low",
                    "abstain": True,
                    "model_used": model_name,
                    "fallback_used": fallback_used,
                }],
                python_validations=[],
                rejection_reasons=["gemini_market_context_not_suitable_for_long_spot:btc_jpy"],
                paper_execution=None,
            )
            await repository.record_auto_entry_decision(response)

        select_statements = []

        def count_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                select_statements.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_selects)
        try:
            analytics = await repository.get_auto_entry_decision_analytics(
                now_ms=NOW + 10,
                timezone_name="Asia/Tokyo",
                sample_limit=10,
            )
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_selects)

        # Six combined all-time/today audit reads plus four ledger summary reads.
        assert len(select_statements) == 10
        all_time = analytics["all_time"]
        today = analytics["today"]

        assert all_time["gemini_model_assessment_counts"] == {
            "gemini-3.5-flash-lite": 1,
            "gemini-3.8-flash": 1,
        }
        assert all_time["gemini_decisions_with_model_metadata"] == 2
        assert all_time["gemini_primary_model_decisions_count"] == 1
        assert all_time["gemini_fallback_used_decisions_count"] == 1
        assert all_time["gemini_fallback_decision_rate_pct"] == Decimal("50")
        assert all_time["gemini_model_usage_sampled_decisions"] == 2
        assert all_time["gemini_model_usage_counts_complete"] is True
        assert today["gemini_fallback_used_decisions_count"] == 1
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_decision_analytics_derives_today_sample_from_newest_all_time_sample():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        day_ms = 24 * 60 * 60 * 1000
        for offset, state, reason in (
            (-2 * day_ms, "disabled", "previous_day_old"),
            (-day_ms, "no_trade", "previous_day_new"),
            (-1, "no_trade", "today_only"),
        ):
            response = SimpleNamespace(
                generated_at_ms=NOW + offset,
                state=state,
                scanner_eligible_pairs=2,
                pairs_evaluated=1,
                selected_pair=None,
                selected_strategy=None,
                selection_status=None,
                gemini_assessments=[],
                python_validations=[],
                rejection_reasons=[reason],
                paper_execution=None,
            )
            await repository.record_auto_entry_decision(response)

        analytics = await repository.get_auto_entry_decision_analytics(
            now_ms=NOW + 10,
            timezone_name="Asia/Tokyo",
            sample_limit=2,
        )
        all_time = analytics["all_time"]
        today = analytics["today"]

        assert all_time["total_decisions"] == 3
        assert all_time["rejection_reason_sampled_decisions"] == 2
        assert all_time["rejection_reason_counts_complete"] is False
        assert today["total_decisions"] == 1
        assert today["state_counts"] == {"no_trade": 1}
        assert today["rejection_reason_sampled_decisions"] == 1
        assert today["rejection_reason_counts_complete"] is True
        assert today["rejection_reason_counts"] == [
            {"reason": "today_only", "count": 1}
        ]
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_decision_analytics_keeps_fallback_rate_undefined_without_model_metadata():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        response = SimpleNamespace(
            generated_at_ms=NOW + 1,
            state="no_trade",
            scanner_eligible_pairs=1,
            pairs_evaluated=1,
            selected_pair=None,
            selected_strategy=None,
            selection_status=None,
            gemini_assessments=[],
            python_validations=[],
            rejection_reasons=["gemini_primary_analysis_failed"],
            paper_execution=None,
        )
        await repository.record_auto_entry_decision(response)

        analytics = await repository.get_auto_entry_decision_analytics(
            now_ms=NOW + 2,
            timezone_name="Asia/Tokyo",
            sample_limit=10,
        )
        all_time = analytics["all_time"]

        assert all_time["gemini_decisions_with_model_metadata"] == 0
        assert all_time["gemini_fallback_used_decisions_count"] == 0
        assert all_time["gemini_fallback_decision_rate_pct"] is None
        assert all_time["gemini_model_usage_counts_complete"] is True
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_interrupted_scheduler_job_can_be_reclaimed_before_hourly_interval(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-auto-entry-interrupted-recovery.db'}"
    )
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        assert await repository.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW,
            interval_ms=3_600_000,
        )
        await repository.complete_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW + 1_000,
            success=False,
            state="interrupted",
            error="scheduler_shutdown_during_auto_entry",
        )

        assert await repository.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW + 1_001,
            interval_ms=3_600_000,
        )
        status = await repository.get_scheduler_job_status(
            job_name="autonomous-paper-entry"
        )
        assert status["last_state"] == "running"
        assert status["last_started_at_ms"] == NOW + 1_001
        assert status["last_error"] == (
            "reclaimed interrupted job after scheduler shutdown"
        )
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_realized_exits_are_attributed_to_the_originating_entry_strategy():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="strategy-buy",
            now_ms=NOW + 1,
            metadata_json={"strategy": "trend_pullback"},
        )
        await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("0.001"),
            price=Decimal("11000000"), fee_jpy=Decimal("11"),
            idempotency_key="strategy-sell",
            now_ms=NOW + 2,
            metadata_json={"exit_reason": "take_profit"},
        )

        summary = await repository.get_performance_ledger_summary()
        assert summary["unattributed_exit_count"] == 0
        assert summary["strategy_realized_outcomes"] == [{
            "strategy": "trend_pullback",
            "realized_exit_count": 1,
            "winning_exits": 1,
            "losing_exits": 0,
            "breakeven_exits": 0,
            "win_rate_pct": Decimal("100"),
            "net_realized_pnl_jpy": Decimal("979"),
            "gross_profit_jpy": Decimal("979"),
            "gross_loss_jpy": Decimal("0"),
            "profit_factor": None,
        }]
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_fifo_lots_attribute_realized_pnl_to_each_entry_strategy():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("1"),
            price=Decimal("10000"), fee_jpy=Decimal("10"),
            idempotency_key="fifo-buy-trend", now_ms=NOW + 1,
            metadata_json={"strategy": "trend_pullback"},
        )
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("1"),
            price=Decimal("12000"), fee_jpy=Decimal("12"),
            idempotency_key="fifo-buy-breakout", now_ms=NOW + 2,
            metadata_json={"strategy": "confirmed_breakout"},
        )

        # The first SELL closes the first strategy lot and half of the second lot.
        await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("1.5"),
            price=Decimal("13000"), fee_jpy=Decimal("15"),
            idempotency_key="fifo-sell-partial", now_ms=NOW + 3,
        )
        await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("0.5"),
            price=Decimal("11000"), fee_jpy=Decimal("5"),
            idempotency_key="fifo-sell-final", now_ms=NOW + 4,
        )

        summary = await repository.get_performance_ledger_summary()
        outcomes = {item["strategy"]: item for item in summary["strategy_realized_outcomes"]}

        assert summary["realized_exit_count"] == 2
        assert summary["net_realized_pnl_jpy"] == Decimal("2958")
        assert summary["unattributed_exit_count"] == 0
        assert outcomes["trend_pullback"]["realized_exit_count"] == 1
        assert outcomes["trend_pullback"]["net_realized_pnl_jpy"] == Decimal("2980")
        assert outcomes["confirmed_breakout"]["realized_exit_count"] == 2
        assert outcomes["confirmed_breakout"]["winning_exits"] == 1
        assert outcomes["confirmed_breakout"]["losing_exits"] == 1
        assert outcomes["confirmed_breakout"]["net_realized_pnl_jpy"] == Decimal("-22")
        assert Decimal("0.9") < outcomes["confirmed_breakout"]["profit_factor"] < Decimal("1")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_open_inventory_is_attributed_to_each_originating_buy_strategy():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="open-trend-buy", now_ms=NOW + 1,
            metadata_json={"strategy": "trend_pullback"},
        )
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.002"),
            price=Decimal("11000000"), fee_jpy=Decimal("22"),
            idempotency_key="open-breakout-btc-buy", now_ms=NOW + 2,
            metadata_json={"strategy": "confirmed_breakout"},
        )
        await repository.record_fill(
            pair="eth_jpy", side="buy", quantity=Decimal("0.05"),
            price=Decimal("100000"), fee_jpy=Decimal("5"),
            idempotency_key="open-breakout-eth-buy", now_ms=NOW + 3,
            metadata_json={"strategy": "confirmed_breakout"},
        )

        summary = await repository.get_performance_ledger_summary()
        exposure = {
            item["strategy"]: item["positions"]
            for item in summary["strategy_open_exposure"]
        }

        assert exposure["trend_pullback"] == [{
            "pair": "btc_jpy",
            "open_lot_count": 1,
            "quantity": Decimal("0.001"),
            "cost_basis_jpy": Decimal("10010"),
        }]
        breakout_positions = exposure["confirmed_breakout"]
        assert [item["pair"] for item in breakout_positions] == ["btc_jpy", "eth_jpy"]
        assert all(item["open_lot_count"] == 1 for item in breakout_positions)
        assert abs(breakout_positions[0]["quantity"] - Decimal("0.002")) < Decimal("1e-12")
        assert abs(breakout_positions[0]["cost_basis_jpy"] - Decimal("22022")) < Decimal("1e-9")
        assert abs(breakout_positions[1]["quantity"] - Decimal("0.05")) < Decimal("1e-12")
        assert abs(breakout_positions[1]["cost_basis_jpy"] - Decimal("5005")) < Decimal("1e-9")
        assert summary["unattributed_open_exposure"] == []
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_legacy_open_positions_are_backfilled_as_unattributed_fifo_lots():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("10"),
            price=Decimal("1000"), fee_jpy=Decimal("10"),
            idempotency_key="legacy-position-buy", now_ms=NOW + 1,
            metadata_json={"strategy": "must_not_be_inferred"},
        )

        # Simulate a position left behind by the pre-lot schema, then run initialization.
        async with repository.engine.begin() as connection:
            await connection.execute(paper_position_lots.delete())
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW + 2,
        )
        await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("10"),
            price=Decimal("1100"), fee_jpy=Decimal("11"),
            idempotency_key="legacy-position-sell", now_ms=NOW + 3,
        )

        summary = await repository.get_performance_ledger_summary()
        assert summary["net_realized_pnl_jpy"] == Decimal("979")
        assert summary["strategy_realized_outcomes"] == []
        assert summary["unattributed_exit_count"] == 1
        assert summary["unattributed_realized_pnl_jpy"] == Decimal("979")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_initialize_upgrades_legacy_sqlite_exit_schema_and_creates_lot_table():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        # Recreate the table as it existed before the sell_order_id column was added.
        async with repository.engine.begin() as connection:
            await connection.execute(text("DROP TABLE paper_realized_exits"))
            await connection.execute(text("""
                CREATE TABLE paper_realized_exits (
                    exit_id VARCHAR(64) PRIMARY KEY,
                    account_id VARCHAR(40) NOT NULL REFERENCES paper_accounts(account_id),
                    pair VARCHAR(40) NOT NULL,
                    quantity NUMERIC(38, 18) NOT NULL,
                    realized_pnl_jpy NUMERIC(38, 18) NOT NULL,
                    timestamp_ms BIGINT NOT NULL,
                    entry_order_id VARCHAR(64)
                )
            """))
            await connection.execute(text("DROP TABLE paper_position_lots"))

        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW + 1,
        )
        async with repository.engine.connect() as connection:
            exit_columns = await connection.run_sync(
                lambda sync_connection: {
                    column["name"]
                    for column in sqlalchemy_inspect(sync_connection).get_columns("paper_realized_exits")
                }
            )
            lot_table_exists = await connection.run_sync(
                lambda sync_connection: sqlalchemy_inspect(sync_connection).has_table("paper_position_lots")
            )

        assert "sell_order_id" in exit_columns
        assert lot_table_exists is True
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_scheduler_job_statuses_fetch_multiple_checkpoints_and_omit_unknown_keys():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        assert await repository.claim_scheduler_job(
            job_name="checkpoint-completed", now_ms=NOW, interval_ms=3_600_000,
        )
        await repository.complete_scheduler_job(
            job_name="checkpoint-completed", now_ms=NOW + 1,
            success=True, state="completed",
        )
        assert await repository.claim_scheduler_job(
            job_name="checkpoint-running", now_ms=NOW + 2, interval_ms=3_600_000,
        )

        statuses = await repository.get_scheduler_job_statuses(job_names=[
            "checkpoint-completed",
            "checkpoint-running",
            "missing-checkpoint",
            "checkpoint-completed",
        ])

        assert set(statuses) == {"checkpoint-completed", "checkpoint-running"}
        assert statuses["checkpoint-completed"]["last_state"] == "completed"
        assert statuses["checkpoint-running"]["last_state"] == "running"
        assert await repository.get_scheduler_job_statuses(job_names=[]) == {}
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_decision_audit_keeps_all_pair_evidence_beyond_three_rows():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        pairs = [f"coin{index}_jpy" for index in range(1, 13)]
        response = SimpleNamespace(
            generated_at_ms=NOW + 1,
            state="no_trade",
            scanner_eligible_pairs=len(pairs),
            pairs_evaluated=len(pairs),
            selected_pair=None,
            selected_strategy=None,
            selection_status=None,
            gemini_assessments=[
                {
                    "pair": pair,
                    "market_bias": "neutral",
                    "trend_state": "range",
                    "momentum_state": "mixed",
                    "volatility_risk": "moderate",
                    "liquidity_risk": "low",
                    "news_risk": "low",
                    "abstain": True,
                    "model_used": "gemini-3.8-flash",
                    "fallback_used": False,
                }
                for pair in pairs
            ],
            python_validations=[
                {
                    "pair": pair,
                    "state": "rejected",
                    "news_guard_state": "clear",
                    "passing_strategies": [],
                    "rejection_reasons": ["no_strategy_candidate"],
                }
                for pair in pairs[3:]
            ],
            rejection_reasons=[
                f"python_strategy_validation_failed:{pair}" for pair in pairs[3:]
            ],
            paper_execution=None,
        )

        audit_id = await repository.record_auto_entry_decision(response)
        rows = await repository.list_recent_auto_entry_decisions(limit=5)
        stored = next(row for row in rows if row["audit_id"] == audit_id)

        assert len(stored["gemini_assessments_json"]) == 12
        assert len(stored["python_validations_json"]) == 9
        assert len(stored["rejection_reasons_json"]) == 9
        assert stored["gemini_assessments_json"][-1]["pair"] == "coin12_jpy"
        assert stored["python_validations_json"][-1]["pair"] == "coin12_jpy"
    finally:
        await repository.close()
