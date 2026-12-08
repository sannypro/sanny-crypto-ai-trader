from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from sanny_crypto.paper.models import PaperAutoEntryCycleResponse
from sanny_crypto.paper.shadow import HORIZONS_MS, PaperShadowTradeTracker
from sanny_crypto.paper.storage import (
    SQLAlchemyPaperLedgerRepository,
    paper_entry_decision_audits,
    paper_shadow_trade_outcomes,
)


NOW = 1_800_000_000_000


def shadow_candidate():
    return {
        "pair": "btc_jpy",
        "strategy": "trend_pullback",
        "blocked_stage": "python",
        "rejection_reasons": ["python_strategy_validation_failed:btc_jpy"],
        "entry_price_jpy": "100",
        "entry_price_source": "best_ask",
        "fee_bps_per_side": "12",
        "slippage_bps_per_side": "5",
        "spread_cost_bps": "10",
        "reference_notional_jpy": "10000",
    }


class FakeShadowLedger:
    def __init__(self, rows):
        self.rows = rows
        self.updates = []

    async def list_pending_shadow_trades(self, *, limit):
        assert limit == 250
        return self.rows[:limit]

    async def list_due_pending_shadow_trades(
        self, *, now_ms, retry_interval_ms, limit
    ):
        assert limit == 250
        offsets = {"1h": 3_600_000, "4h": 14_400_000, "24h": 86_400_000}
        eligible = []
        for row in self.rows:
            generated = int(row["generated_at_ms"])
            horizons = row.get("horizon_results_json") or {}
            for name, offset in offsets.items():
                horizon = horizons.get(name) or {}
                last_checked = horizon.get("last_checked_at_ms")
                if (
                    horizon.get("status") != "resolved"
                    and generated <= now_ms - offset
                    and (
                        last_checked is None
                        or int(last_checked) <= now_ms - retry_interval_ms
                    )
                ):
                    eligible.append(row)
                    break
        return eligible[:limit]

    async def update_shadow_trade_horizons(
        self, *, shadow_id, horizon_results_json, updated_at_ms
    ):
        self.updates.append({
            "shadow_id": shadow_id,
            "horizon_results_json": horizon_results_json,
            "updated_at_ms": updated_at_ms,
        })
        return True


class FakeMarketData:
    def __init__(self, events):
        self.events = events
        self.calls = []

    async def list_candle_events(self, *, pair, interval, limit):
        self.calls.append((pair, interval, limit))
        return self.events


def candle_event(*, timestamp_ms, close, source="rest_historical", is_closed=True):
    return SimpleNamespace(
        pair="btc_jpy",
        event_type="candle",
        source=source,
        event_timestamp_ms=timestamp_ms,
        payload={
            "interval": "1min",
            "close": str(close),
            "is_closed": is_closed,
        },
    )


@pytest.mark.asyncio
async def test_shadow_audit_is_persisted_separately_from_paper_orders_and_cash():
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
            shadow_candidates=[shadow_candidate()],
            rejection_reasons=["python_strategy_validation_failed:btc_jpy"],
        )

        audit_id = await repository.record_auto_entry_decision(response)
        items = await repository.list_recent_shadow_trades(limit=10)
        pending = await repository.list_pending_shadow_trades(limit=250)
        portfolio = await repository.get_portfolio_snapshot(limit=10)

        assert len(items) == len(pending) == 1
        assert items[0]["audit_id"] == audit_id
        assert set(items[0]) == {
            "shadow_id", "audit_id", "generated_at_ms", "pair", "strategy",
            "blocked_stage", "rejection_reasons_json", "entry_price_jpy",
            "horizon_results_json",
        }
        assert items[0]["pair"] == "btc_jpy"
        assert items[0]["blocked_stage"] == "python"
        assert items[0]["entry_price_jpy"] == Decimal("100")
        assert items[0]["horizon_results_json"]["1h"]["status"] == "pending"
        assert items[0]["horizon_results_json"]["4h"]["status"] == "pending"
        assert items[0]["horizon_results_json"]["24h"]["status"] == "pending"
        assert portfolio.account.cash_balance_jpy == Decimal("100000")
        assert portfolio.recent_orders == []
        assert portfolio.recent_fills == []
        assert portfolio.open_positions == []
        resolved_horizons = {
            horizon: {"status": "resolved"}
            for horizon in HORIZONS_MS
        }
        assert await repository.update_shadow_trade_horizons(
            shadow_id=items[0]["shadow_id"],
            horizon_results_json=resolved_horizons,
            updated_at_ms=NOW + HORIZONS_MS["24h"],
        )
        assert await repository.list_pending_shadow_trades(limit=250) == []
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_shadow_tracker_uses_only_closed_forward_candles_and_nets_configured_costs():
    entry_at = NOW
    target_1h = entry_at + HORIZONS_MS["1h"]
    row = {
        "shadow_id": "shadow-1",
        "generated_at_ms": entry_at,
        "pair": "btc_jpy",
        "entry_price_jpy": Decimal("100"),
        "fee_bps_per_side": Decimal("12"),
        "slippage_bps_per_side": Decimal("5"),
        "spread_cost_bps": Decimal("10"),
        "reference_notional_jpy": Decimal("10000"),
        "horizon_results_json": {
            horizon: {
                "status": "pending",
                "target_at_ms": entry_at + offset,
            }
            for horizon, offset in HORIZONS_MS.items()
        },
    }
    market = FakeMarketData([
        candle_event(
            timestamp_ms=entry_at - 60_000,
            close="200",
        ),
        candle_event(
            timestamp_ms=target_1h,
            close="100.5",
        ),
        candle_event(
            timestamp_ms=target_1h + 60_000,
            close="999",
            source="socketio",
            is_closed=False,
        ),
    ])
    ledger = FakeShadowLedger([row])
    tracker = PaperShadowTradeTracker(
        paper_ledger_repository=ledger,
        market_data_repository=market,
    )

    updated = await tracker.process_pending(now_ms=target_1h + 60_000)

    assert updated == 1
    assert market.calls == [("btc_jpy", "1min", 1600)]
    saved = ledger.updates[0]["horizon_results_json"]
    one_hour = saved["1h"]
    assert one_hour["status"] == "resolved"
    assert one_hour["data_status"] == "closed_future_candle"
    assert Decimal(one_hour["gross_return_bps"]) == Decimal("50.00")
    # 12 bps fee x 2 + 5 bps slippage x 2 + 10 bps spread = 44 bps.
    assert Decimal(one_hour["estimated_cost_bps"]) == Decimal("44.00")
    assert Decimal(one_hour["net_return_bps"]) == Decimal("6.00")
    assert Decimal(one_hour["estimated_net_pnl_jpy"]) == Decimal("6.00")
    assert one_hour["outcome"] == "profitable"
    assert saved["4h"]["status"] == "pending"
    assert saved["24h"]["status"] == "pending"


@pytest.mark.asyncio
async def test_shadow_tracker_never_resolves_from_predecision_or_unclosed_candles():
    entry_at = NOW
    target_1h = entry_at + HORIZONS_MS["1h"]
    row = {
        "shadow_id": "shadow-2",
        "generated_at_ms": entry_at,
        "pair": "btc_jpy",
        "entry_price_jpy": "100",
        "fee_bps_per_side": "12",
        "slippage_bps_per_side": "5",
        "spread_cost_bps": "10",
        "reference_notional_jpy": "10000",
        "horizon_results_json": {
            horizon: {"status": "pending", "target_at_ms": entry_at + offset}
            for horizon, offset in HORIZONS_MS.items()
        },
    }
    market = FakeMarketData([
        candle_event(timestamp_ms=entry_at - 60_000, close="250"),
        candle_event(
            timestamp_ms=target_1h,
            close="80",
            source="socketio",
            is_closed=False,
        ),
    ])
    ledger = FakeShadowLedger([row])
    tracker = PaperShadowTradeTracker(
        paper_ledger_repository=ledger,
        market_data_repository=market,
    )

    updated = await tracker.process_pending(now_ms=target_1h + 60_000)

    assert updated == 1
    saved = ledger.updates[0]["horizon_results_json"]
    assert saved["1h"]["status"] == "pending"
    assert saved["1h"]["data_status"] == "awaiting_closed_future_candle"
    assert saved["4h"]["status"] == "pending"
    assert saved["24h"]["status"] == "pending"


@pytest.mark.asyncio
async def test_shadow_tracker_preserves_per_horizon_retry_cooldown_when_another_horizon_is_due():
    entry_at = NOW - HORIZONS_MS["4h"] - 1
    recent_check = NOW - 30_000
    row = {
        "shadow_id": "shadow-cooldown",
        "generated_at_ms": entry_at,
        "pair": "btc_jpy",
        "entry_price_jpy": "100",
        "fee_bps_per_side": "12",
        "slippage_bps_per_side": "5",
        "spread_cost_bps": "10",
        "reference_notional_jpy": "10000",
        "horizon_results_json": {
            "1h": {
                "status": "pending",
                "last_checked_at_ms": recent_check,
            },
            "4h": {"status": "pending"},
            "24h": {"status": "pending"},
        },
    }
    ledger = FakeShadowLedger([row])
    tracker = PaperShadowTradeTracker(
        paper_ledger_repository=ledger,
        market_data_repository=FakeMarketData([]),
        check_interval_ms=60_000,
    )

    assert await tracker.process_pending(now_ms=NOW) == 1
    saved = ledger.updates[0]["horizon_results_json"]
    assert saved["1h"]["last_checked_at_ms"] == recent_check
    assert "last_checked_at_ms" not in saved["4h"]
    assert saved["4h"]["data_status"] == "awaiting_closed_future_candle"
    assert saved["4h"]["last_checked_at_ms"] == NOW


@pytest.mark.asyncio
async def test_shadow_tracker_check_interval_prevents_duplicate_polling():
    ledger = FakeShadowLedger([])
    market = FakeMarketData([])
    tracker = PaperShadowTradeTracker(
        paper_ledger_repository=ledger,
        market_data_repository=market,
        check_interval_ms=60_000,
    )

    assert await tracker.process_pending(now_ms=NOW) == 0
    assert await tracker.process_pending(now_ms=NOW + 15_000) == 0
    assert market.calls == []


def candidate_for(pair, stage, reason):
    item = shadow_candidate()
    item["pair"] = pair
    item["blocked_stage"] = stage
    item["rejection_reasons"] = [reason]
    return item


@pytest.mark.asyncio
async def test_due_shadow_query_skips_future_and_recently_checked_rows_and_interleaves_pairs():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        audit_id = "a" * 32
        async with repository.engine.begin() as connection:
            await connection.execute(paper_entry_decision_audits.insert().values(
                audit_id=audit_id,
                generated_at_ms=NOW,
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

            def row(shadow_id, pair, generated_at_ms, horizons=None):
                return {
                    "shadow_id": shadow_id,
                    "audit_id": audit_id,
                    "generated_at_ms": generated_at_ms,
                    "pair": pair,
                    "strategy": None,
                    "blocked_stage": "python",
                    "rejection_reasons_json": [],
                    "entry_price_jpy": Decimal("100"),
                    "entry_price_source": "best_ask",
                    "fee_bps_per_side": Decimal("12"),
                    "slippage_bps_per_side": Decimal("5"),
                    "spread_cost_bps": Decimal("10"),
                    "reference_notional_jpy": Decimal("10000"),
                    "horizon_results_json": horizons or {
                        name: {"status": "pending"} for name in HORIZONS_MS
                    },
                    "all_horizons_resolved": False,
                    "created_at_ms": generated_at_ms,
                    "updated_at_ms": generated_at_ms,
                }

            rows = [
                row("a1", "btc_jpy", NOW - HORIZONS_MS["1h"] - 1),
                row("a2", "btc_jpy", NOW - HORIZONS_MS["1h"] - 2),
                row("a3", "btc_jpy", NOW - HORIZONS_MS["1h"] - 3),
                row("b1", "eth_jpy", NOW - HORIZONS_MS["1h"] - 1),
                row("c1", "xrp_jpy", NOW - HORIZONS_MS["1h"] - 1),
                row("future", "doge_jpy", NOW - 30 * 60 * 1000),
                row(
                    "recently-checked",
                    "sol_jpy",
                    NOW - HORIZONS_MS["1h"] - 1,
                    {
                        "1h": {
                            "status": "pending",
                            "last_checked_at_ms": NOW - 30_000,
                        },
                        "4h": {"status": "pending"},
                        "24h": {"status": "pending"},
                    },
                ),
                row(
                    "due-24h",
                    "ada_jpy",
                    NOW - HORIZONS_MS["24h"] - 1,
                    {
                        "1h": {"status": "resolved"},
                        "4h": {"status": "resolved"},
                        "24h": {"status": "pending"},
                    },
                ),
            ]
            await connection.execute(paper_shadow_trade_outcomes.insert(), rows)

        selected = await repository.list_due_pending_shadow_trades(
            now_ms=NOW,
            retry_interval_ms=60_000,
            limit=4,
        )
        assert [item["shadow_id"] for item in selected] == [
            "due-24h", "a3", "b1", "c1"
        ]
        assert "future" not in {item["shadow_id"] for item in selected}
        assert "recently-checked" not in {item["shadow_id"] for item in selected}

        full = await repository.list_due_pending_shadow_trades(
            now_ms=NOW,
            retry_interval_ms=60_000,
            limit=20,
        )
        assert "due-24h" in {item["shadow_id"] for item in full}
        assert "future" not in {item["shadow_id"] for item in full}
        assert "recently-checked" not in {item["shadow_id"] for item in full}
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_shadow_analytics_aggregates_all_candidates_and_reports_bounded_reason_coverage():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        candidates = [
            ("btc_jpy", "python", "python_strategy_validation_failed:btc_jpy"),
            ("eth_jpy", "gemini", "gemini_market_context_not_suitable_for_long_spot:eth_jpy"),
            ("xrp_jpy", "python", "python_strategy_validation_failed:xrp_jpy"),
        ]
        shadow_ids = []
        for pair, stage, reason in candidates:
            response = PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=NOW + len(shadow_ids) * 1000,
                scanner_eligible_pairs=3,
                pairs_evaluated=3,
                shadow_candidates=[candidate_for(pair, stage, reason)],
            )
            await repository.record_auto_entry_decision(response)
            stored = await repository.list_recent_shadow_trades(limit=10)
            shadow_ids.append(next(item["shadow_id"] for item in stored if item["pair"] == pair))

        # Resolve one complete scenario and only the 1h horizon of a second one.
        all_resolved = {
            "1h": {
                "status": "resolved",
                "outcome": "profitable",
                "net_return_bps": "25.00",
                "estimated_net_pnl_jpy": "2.50",
            },
            "4h": {
                "status": "resolved",
                "outcome": "loss",
                "net_return_bps": "-10.00",
                "estimated_net_pnl_jpy": "-1.00",
            },
            "24h": {
                "status": "resolved",
                "outcome": "profitable",
                "net_return_bps": "50.00",
                "estimated_net_pnl_jpy": "5.00",
            },
        }
        assert await repository.update_shadow_trade_horizons(
            shadow_id=shadow_ids[0],
            horizon_results_json=all_resolved,
            updated_at_ms=NOW + 10_000,
        )
        partial = {
            "1h": {
                "status": "resolved",
                "outcome": "loss",
                "net_return_bps": "-55.00",
                "estimated_net_pnl_jpy": "-5.50",
            },
            "4h": {"status": "pending"},
            "24h": {"status": "pending"},
        }
        assert await repository.update_shadow_trade_horizons(
            shadow_id=shadow_ids[1],
            horizon_results_json=partial,
            updated_at_ms=NOW + 11_000,
        )

        analytics_selects = []

        def count_analytics_reads(
            _connection, _cursor, statement, _parameters, _context, _many
        ):
            normalized = statement.lstrip().upper()
            if normalized.startswith(("SELECT", "WITH")):
                analytics_selects.append(statement)

        event.listen(
            repository.engine.sync_engine,
            "before_cursor_execute",
            count_analytics_reads,
        )
        try:
            analytics = await repository.get_shadow_trade_analytics(
                now_ms=NOW + 20_000,
                sample_limit=2,
            )
        finally:
            event.remove(
                repository.engine.sync_engine,
                "before_cursor_execute",
                count_analytics_reads,
            )

        # Two combined overall/by-stage CTE reads plus one bounded sample read.
        assert len(analytics_selects) == 3

        all_time = analytics["all_time"]
        assert all_time["total_candidates"] == 3
        assert all_time["tracking_candidates"] == 2
        assert all_time["fully_resolved_candidates"] == 1
        assert all_time["horizons"]["1h"]["resolved"] == 2
        assert all_time["horizons"]["1h"]["profitable"] == 1
        assert all_time["horizons"]["1h"]["loss"] == 1
        assert all_time["horizons"]["1h"]["win_rate_pct"] == 50.0
        assert all_time["horizons"]["4h"]["resolved"] == 1
        assert all_time["horizons"]["24h"]["resolved"] == 1
        stage_counts = {
            item["blocked_stage"]: item["total_candidates"]
            for item in all_time["by_stage"]
        }
        assert stage_counts == {"python": 2, "gemini": 1}
        sample = analytics["reason_sample"]
        assert sample["sampled_candidates"] == 2
        assert sample["total_candidates"] == 3
        assert sample["complete"] is False
        assert sample["top_reasons"]
        assert analytics["last_7d"]["total_candidates"] == 3
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_shadow_analytics_returns_zero_scope_when_no_candidates_exist():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        analytics = await repository.get_shadow_trade_analytics(
            now_ms=NOW + 1,
            sample_limit=10,
        )
        for scope_name in ("all_time", "last_7d"):
            scope = analytics[scope_name]
            assert scope["total_candidates"] == 0
            assert scope["tracking_candidates"] == 0
            assert scope["fully_resolved_candidates"] == 0
            assert scope["by_stage"] == []
            assert scope["horizons"]["1h"]["resolved"] == 0
            assert scope["horizons"]["1h"]["win_rate_pct"] is None
        assert analytics["reason_sample"]["sampled_candidates"] == 0
        assert analytics["reason_sample"]["complete"] is True
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_shadow_tracker_processes_pending_pairs_in_fair_bounded_batches():
    pairs = ["btc_jpy", "eth_jpy", "xrp_jpy", "sol_jpy", "ada_jpy", "dot_jpy"]
    rows = [
        {
            "shadow_id": f"shadow-{pair}",
            "generated_at_ms": NOW - HORIZONS_MS["24h"] - 1,
            "pair": pair,
            "entry_price_jpy": "100",
            "fee_bps_per_side": "12",
            "slippage_bps_per_side": "5",
            "spread_cost_bps": "10",
            "reference_notional_jpy": "10000",
            "horizon_results_json": {
                horizon: {"status": "pending", "target_at_ms": NOW + offset}
                for horizon, offset in HORIZONS_MS.items()
            },
        }
        for pair in pairs
    ]
    market = FakeMarketData([])
    tracker = PaperShadowTradeTracker(
        paper_ledger_repository=FakeShadowLedger(rows),
        market_data_repository=market,
        check_interval_ms=60_000,
        max_pairs_per_check=4,
    )

    assert await tracker.process_pending(now_ms=NOW) == 4
    first_batch = [call[0] for call in market.calls]
    assert first_batch == ["ada_jpy", "btc_jpy", "dot_jpy", "eth_jpy"]

    assert await tracker.process_pending(now_ms=NOW + 60_000) == 4
    second_batch = [call[0] for call in market.calls[4:]]
    assert second_batch == ["sol_jpy", "xrp_jpy", "ada_jpy", "btc_jpy"]
