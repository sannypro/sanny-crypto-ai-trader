from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from sanny_crypto.paper.runner import (
    backfill_task_job_name,
    build_backfill_tasks,
    run_resumable_backfill_tasks,
)
from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository


NOW = 1_800_000_000_000


class FlakyBitbankClient:
    def __init__(self):
        self.calls = []
        self.fail_once_for = set()

    async def get_candlesticks(self, pair, interval, *, date):
        key = (pair, interval, date)
        self.calls.append(key)
        if key in self.fail_once_for:
            self.fail_once_for.remove(key)
            raise TimeoutError("temporary public market-data timeout")
        return [{"timestamp": date, "interval": interval}]


class FakeMarketDataProcessor:
    async def ingest_candles(self, candles, *, source):
        assert source == "rest_historical"
        return SimpleNamespace(
            accepted=len(candles),
            duplicates=0,
            stale=0,
            out_of_order=0,
            future_timestamp=0,
        )


def test_backfill_plan_prioritizes_pairs_and_interleaves_timeframes():
    today = date(2026, 12, 4)
    tasks = build_backfill_tasks(
        ["BTC_JPY", "eth_jpy", "BTC_JPY"],
        today=today,
        lookback_days=2,
    )

    assert len(tasks) == 12
    assert tasks[:8] == [
        ("btc_jpy", date(2026, 12, 2), "1min"),
        ("btc_jpy", date(2026, 12, 2), "5min"),
        ("btc_jpy", date(2026, 12, 2), "15min"),
        ("btc_jpy", date(2026, 12, 3), "1min"),
        ("btc_jpy", date(2026, 12, 3), "5min"),
        ("btc_jpy", date(2026, 12, 3), "15min"),
        ("eth_jpy", date(2026, 12, 2), "1min"),
        ("eth_jpy", date(2026, 12, 2), "5min"),
    ]
    assert all(task_date < today for _, task_date, _ in tasks)
    assert backfill_task_job_name("btc_jpy", today, "1min") == (
        "candle-bf-btc-jpy-20261204-1min"
    )


@pytest.mark.asyncio
async def test_resumable_backfill_skips_completed_and_retries_failed_task():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()
    processor = FakeMarketDataProcessor()
    today = date(2026, 12, 4)
    completed_task = ("btc_jpy", today - timedelta(days=2), "1min")
    retry_task = ("btc_jpy", today - timedelta(days=1), "1min")
    unvisited_task = ("eth_jpy", today - timedelta(days=1), "1min")
    completed_name = backfill_task_job_name(*completed_task)
    retry_name = backfill_task_job_name(*retry_task)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        assert await repository.claim_scheduler_job(
            job_name=completed_name,
            now_ms=NOW,
            interval_ms=15 * 60 * 1000,
        )
        await repository.complete_scheduler_job(
            job_name=completed_name,
            now_ms=NOW + 1,
            success=True,
            state="completed",
        )

        client.fail_once_for.add((retry_task[0], retry_task[2], retry_task[1].strftime("%Y%m%d")))
        first = await run_resumable_backfill_tasks(
            repository,
            client,
            processor,
            [completed_task, retry_task, unvisited_task],
            now_ms=NOW + 2,
            max_tasks=1,
        )

        assert first["tasks_skipped_completed"] == 1
        assert first["tasks_attempted"] == 1
        assert first["tasks_failed"] == 1
        assert first["budget_exhausted"] is True
        assert first["unvisited_tasks"] == 1
        failed_status = await repository.get_scheduler_job_status(job_name=retry_name)
        assert failed_status["last_state"] == "error"

        second = await run_resumable_backfill_tasks(
            repository,
            client,
            processor,
            [completed_task, retry_task, unvisited_task],
            now_ms=NOW + 15 * 60 * 1000 + 3,
            max_tasks=2,
        )

        assert second["tasks_skipped_completed"] == 1
        assert second["tasks_attempted"] == 2
        assert second["tasks_completed"] == 2
        assert len(client.calls) == 3
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_never_attempted_tasks_are_not_starved_by_repeated_failures():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()
    processor = FakeMarketDataProcessor()
    today = date(2026, 12, 4)
    failed_tasks = [
        ("btc_jpy", today - timedelta(days=2), "1min"),
        ("eth_jpy", today - timedelta(days=2), "1min"),
    ]
    new_tasks = [
        ("xrp_jpy", today - timedelta(days=2), "1min"),
        ("btc_jpy", today - timedelta(days=1), "5min"),
    ]

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        for task in failed_tasks:
            name = backfill_task_job_name(*task)
            assert await repository.claim_scheduler_job(
                job_name=name,
                now_ms=NOW,
                interval_ms=15 * 60 * 1000,
            )
            await repository.complete_scheduler_job(
                job_name=name,
                now_ms=NOW + 1,
                success=False,
                state="error",
                error="temporary failure",
            )

        first = await run_resumable_backfill_tasks(
            repository,
            client,
            processor,
            failed_tasks + new_tasks,
            now_ms=NOW + 15 * 60 * 1000 + 2,
            max_tasks=2,
        )

        assert first["tasks_attempted"] == 2
        assert first["tasks_completed"] == 2
        assert first["unvisited_tasks"] == 2
        assert [call[0] for call in client.calls] == ["xrp_jpy", "btc_jpy"]

        second = await run_resumable_backfill_tasks(
            repository,
            client,
            processor,
            failed_tasks + new_tasks,
            now_ms=NOW + 30 * 60 * 1000 + 3,
            max_tasks=2,
        )

        assert second["tasks_attempted"] == 2
        assert second["tasks_completed"] == 2
        assert [call[0] for call in client.calls[2:]] == ["btc_jpy", "eth_jpy"]
    finally:
        await repository.close()
