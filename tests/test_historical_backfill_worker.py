from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import OperationalError

import sanny_crypto.market_data.backfill_worker as backfill_worker
from sanny_crypto.market_data.backfill_worker import HistoricalBackfillWorker
from sanny_crypto.selection.models import SelectionDataReadinessResponse


@pytest.mark.asyncio
async def test_backfill_worker_includes_active_pairs_even_when_not_trade_eligible(
    monkeypatch,
):
    now_ms = int(datetime(2026, 12, 5, 9, 0, tzinfo=timezone.utc).timestamp() * 1000)
    candidates = [
        SimpleNamespace(
            pair="btc_jpy", state="eligible", enabled=True,
            exchange_status="NORMAL", rejection_reasons=[],
        ),
        SimpleNamespace(
            pair="eth_jpy", state="eligible", enabled=True,
            exchange_status="NORMAL", rejection_reasons=[],
        ),
        SimpleNamespace(
            pair="xrp_jpy", state="rejected", enabled=True,
            exchange_status="HALT", rejection_reasons=["exchange_status_halt"],
        ),
        SimpleNamespace(
            pair="lowliq_jpy", state="rejected", enabled=True,
            exchange_status="NORMAL", rejection_reasons=["turnover_below_minimum"],
        ),
        SimpleNamespace(
            pair="disabled_jpy", state="rejected", enabled=False,
            exchange_status="NORMAL", rejection_reasons=["pair_disabled"],
        ),
        SimpleNamespace(
            pair="suspended_jpy", state="rejected", enabled=True,
            exchange_status="NORMAL", rejection_reasons=["orders_suspended"],
        ),
    ]

    class Catalog:
        async def get_pairs(self):
            return ["btc_jpy", "eth_jpy", "xrp_jpy", "lowliq_jpy"]

        async def get_statuses(self):
            return []

    class MarketClient:
        async def get_tickers(self, *, quote_currency):
            assert quote_currency == "JPY"
            return []

    class Scanner:
        def scan(self, pairs, statuses, tickers, *, quote_currency, limit, now_ms):
            assert quote_currency == "JPY"
            assert limit == 200
            assert now_ms == now_ms_expected
            return SimpleNamespace(candidates=candidates, eligible_count=2, universe_count=len(pairs))

    class Backtest:
        async def load_frames(
            self, pair, *, limit, now_ms, interval_limits=None, log_progress=False,
            history_window_multiplier=None,
        ):
            assert limit == 12000
            assert interval_limits == {"1min": 9600, "5min": 1920, "15min": 640}
            assert log_progress is True
            assert history_window_multiplier == 2
            return {}

    now_ms_expected = now_ms
    calls = {}

    async def fake_backfill_runner(
        repository, client, processor, tasks, *, now_ms, max_tasks
    ):
        calls["repository"] = repository
        calls["client"] = client
        calls["processor"] = processor
        calls["tasks"] = tasks
        calls["now_ms"] = now_ms
        calls["max_tasks"] = max_tasks
        return {
            "tasks_attempted": 12,
            "tasks_completed": 12,
            "tasks_partial": 0,
            "tasks_failed": 0,
            "tasks_deferred": 0,
            "tasks_skipped_completed": 0,
            "budget_exhausted": True,
        }

    monkeypatch.setattr(
        backfill_worker,
        "requires_historical_backfill",
        lambda readiness: readiness.pair in {"btc_jpy", "lowliq_jpy"},
    )
    monkeypatch.setattr(
        backfill_worker.SelectionDataReadiness,
        "evaluate",
        lambda self, pair, frames, *, now_ms: SelectionDataReadinessResponse(
            pair=pair,
            generated_at_ms=now_ms,
            status="insufficient_data" if pair in {"btc_jpy", "lowliq_jpy"} else "ready",
            readiness_code="PENDING_DATA" if pair in {"btc_jpy", "lowliq_jpy"} else "READY",
            eligible_for_walk_forward=pair not in {"btc_jpy", "lowliq_jpy"},
            observed_1m_candles=0,
            observed_5m_candles=0,
            observed_15m_candles=0,
            blocking_reasons=(
                ["insufficient_15min_candles:0_of_640"]
                if pair in {"btc_jpy", "lowliq_jpy"} else []
            ),
        ),
    )
    monkeypatch.setattr(
        backfill_worker, "run_resumable_backfill_tasks", fake_backfill_runner
    )

    async def empty_unfinished():
        return []

    application = SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(
                quote_currency="JPY",
                paper_auto_entry_candle_limit=12000,
            ),
            bitbank_catalog_client=Catalog(),
            bitbank_public_client=MarketClient(),
            market_scanner_engine=Scanner(),
            backtest_service=Backtest(),
            paper_ledger_repository=SimpleNamespace(list_unfinished_backfill_tasks=empty_unfinished),
            market_data_processor=object(),
        )
    )
    worker = HistoricalBackfillWorker(
        application=application,
        interval_seconds=300,
        initial_delay_seconds=0,
        max_tasks_per_cycle=12,
    )

    summary = await worker.run_cycle(now_ms=now_ms)

    assert summary["tasks_attempted"] == 12
    assert calls["now_ms"] == now_ms
    assert calls["max_tasks"] == 12
    assert len(calls["tasks"]) == 54
    assert {task[0] for task in calls["tasks"]} == {"btc_jpy", "lowliq_jpy"}
    assert {task[2] for task in calls["tasks"]} == {"1min", "5min", "15min"}


@pytest.mark.asyncio
async def test_backfill_worker_rejects_unbounded_cycle_configuration():
    application = SimpleNamespace(state=SimpleNamespace())
    with pytest.raises(ValueError, match="between one and 18"):
        HistoricalBackfillWorker(
            application=application,
            max_tasks_per_cycle=19,
        )


@pytest.mark.asyncio
async def test_cycle_lock_skips_duplicate_backfill_triggers():
    worker = HistoricalBackfillWorker(
        application=SimpleNamespace(state=SimpleNamespace()),
        interval_seconds=300,
        initial_delay_seconds=0,
        max_tasks_per_cycle=12,
    )

    async with worker._cycle_lock:
        summary = await worker.run_cycle()

    assert summary["state"] == "already_running"
    assert summary["tasks_attempted"] == 0



def test_readiness_batch_rotates_across_the_full_universe_without_duplicates():
    candidates = [SimpleNamespace(pair=f"coin{i}_jpy") for i in range(11)]
    seen = set()

    for cycle_index in range(4):
        batch = HistoricalBackfillWorker.select_readiness_batch(
            candidates,
            cycle_index=cycle_index,
            batch_size=3,
        )
        pairs = [item.pair for item in batch]
        assert len(pairs) == 3
        assert len(set(pairs)) == 3
        seen.update(pairs)

    assert seen == {f"coin{i}_jpy" for i in range(11)}


def test_readiness_batch_is_stable_across_restarts_and_handles_small_universes():
    candidates = [SimpleNamespace(pair=f"coin{i}_jpy") for i in range(3)]
    first = HistoricalBackfillWorker.select_readiness_batch(
        candidates,
        cycle_index=7,
        batch_size=4,
    )
    second = HistoricalBackfillWorker.select_readiness_batch(
        candidates,
        cycle_index=7,
        batch_size=4,
    )

    assert [item.pair for item in first] == [item.pair for item in second]
    assert len(first) == 3
    with pytest.raises(ValueError, match="at least one"):
        HistoricalBackfillWorker.select_readiness_batch(
            candidates,
            cycle_index=0,
            batch_size=0,
        )


@pytest.mark.asyncio
async def test_backfill_readiness_timeout_defers_only_affected_pair(monkeypatch):
    now_ms = 1_800_000_000_000
    candidates = [
        SimpleNamespace(
            pair=pair, state="eligible", enabled=True,
            exchange_status="NORMAL", rejection_reasons=[],
        )
        for pair in ("btc_jpy", "eth_jpy", "xrp_jpy")
    ]

    class Catalog:
        async def get_pairs(self):
            return [item.pair for item in candidates]

        async def get_statuses(self):
            return []

    class Market:
        async def get_tickers(self, *, quote_currency):
            return []

    class Scanner:
        def scan(self, *args, **kwargs):
            return SimpleNamespace(
                candidates=candidates, eligible_count=3, universe_count=3
            )

    class Backtest:
        async def load_frames(self, pair, **kwargs):
            if pair == "eth_jpy":
                raise OperationalError("SELECT", {}, Exception("statement timeout"))
            return {}

    async def empty_unfinished():
        return []

    captured = {}

    async def fake_runner(repository, client, processor, tasks, **kwargs):
        captured["tasks"] = tasks
        return {
            "tasks_attempted": 0, "tasks_completed": 0, "tasks_partial": 0,
            "tasks_failed": 0, "tasks_deferred": 0,
            "tasks_skipped_completed": 0, "budget_exhausted": False,
        }

    monkeypatch.setattr(
        backfill_worker, "requires_historical_backfill",
        lambda readiness: readiness.pair == "btc_jpy",
    )
    monkeypatch.setattr(
        backfill_worker.SelectionDataReadiness, "evaluate",
        lambda self, pair, frames, *, now_ms: SelectionDataReadinessResponse(
            pair=pair, generated_at_ms=now_ms,
            status="insufficient_data" if pair == "btc_jpy" else "ready",
            readiness_code="PENDING_DATA" if pair == "btc_jpy" else "READY",
            eligible_for_walk_forward=pair != "btc_jpy",
            observed_1m_candles=0, observed_5m_candles=0,
            observed_15m_candles=0,
            blocking_reasons=["insufficient_15min_candles:0_of_640"]
            if pair == "btc_jpy" else [],
        ),
    )
    monkeypatch.setattr(
        backfill_worker, "run_resumable_backfill_tasks", fake_runner
    )

    application = SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(
                quote_currency="JPY", paper_auto_entry_candle_limit=12000
            ),
            bitbank_catalog_client=Catalog(),
            bitbank_public_client=Market(),
            market_scanner_engine=Scanner(),
            backtest_service=Backtest(),
            paper_ledger_repository=SimpleNamespace(
                list_unfinished_backfill_tasks=empty_unfinished
            ),
            market_data_processor=object(),
        )
    )
    worker = HistoricalBackfillWorker(
        application=application, interval_seconds=300,
        initial_delay_seconds=0, readiness_candidates_per_cycle=3,
    )

    summary = await worker.run_cycle(now_ms=now_ms)

    assert summary["readiness_scan_failures"] == 1
    assert {task[0] for task in captured["tasks"]} == {"btc_jpy"}


@pytest.mark.asyncio
async def test_backfill_worker_uses_database_readiness_summary_without_loading_candles(
    monkeypatch,
):
    now_ms = 1_800_000_000_000
    candidate = SimpleNamespace(
        pair="btc_jpy", state="eligible", enabled=True,
        exchange_status="NORMAL", rejection_reasons=[],
    )

    class Catalog:
        async def get_pairs(self):
            return ["btc_jpy"]

        async def get_statuses(self):
            return []

    class Market:
        async def get_tickers(self, *, quote_currency):
            return []

    class Scanner:
        def scan(self, *args, **kwargs):
            return SimpleNamespace(candidates=[candidate], eligible_count=1, universe_count=1)

    class Backtest:
        async def get_readiness_summary(self, pair, *, now_ms, required_counts):
            assert pair == "btc_jpy"
            assert now_ms == now_ms_expected
            assert required_counts == {"1min": 9600, "5min": 1920, "15min": 640}
            summary = {}
            for interval, duration, count in (
                ("1min", 60_000, 9600),
                ("5min", 300_000, 1920),
                ("15min", 900_000, 640),
            ):
                last = now_ms - 2 * duration
                summary[interval] = {
                    "candle_count": count,
                    "first_ts": last - (count - 1) * duration,
                    "last_ts": last,
                    "invalid_or_unclosed_count": 0,
                    "invalid_ohlc_count": 0,
                    "gap_count": 0,
                    "non_monotonic_count": 0,
                }
            return summary

        async def load_frames(self, *args, **kwargs):
            raise AssertionError("full candle rows should not be loaded on the summary path")

    now_ms_expected = now_ms
    calls = {}

    async def fake_runner(repository, client, processor, tasks, *, now_ms, max_tasks):
        calls["tasks"] = tasks
        return {
            "tasks_attempted": 0,
            "tasks_completed": 0,
            "tasks_partial": 0,
            "tasks_failed": 0,
            "tasks_deferred": 0,
            "tasks_skipped_completed": 0,
            "budget_exhausted": False,
        }

    async def empty_unfinished():
        return []

    application = SimpleNamespace(
        state=SimpleNamespace(
            settings=SimpleNamespace(quote_currency="JPY", paper_auto_entry_candle_limit=12000),
            bitbank_catalog_client=Catalog(),
            bitbank_public_client=Market(),
            market_scanner_engine=Scanner(),
            backtest_service=Backtest(),
            paper_ledger_repository=SimpleNamespace(
                list_unfinished_backfill_tasks=empty_unfinished
            ),
            market_data_processor=object(),
        )
    )
    monkeypatch.setattr(backfill_worker, "run_resumable_backfill_tasks", fake_runner)
    worker = HistoricalBackfillWorker(
        application=application,
        interval_seconds=300,
        initial_delay_seconds=0,
        max_tasks_per_cycle=12,
    )

    summary = await worker.run_cycle(now_ms=now_ms)

    assert summary["tasks_attempted"] == 0
    assert calls["tasks"] == []

