from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from sanny_crypto.exchange.bitbank.models import Candle
from sanny_crypto.paper.runner import (
    backfill_task_job_name,
    backfill_timestamp_fingerprint,
    build_backfill_tasks,
    parse_backfill_task_job_name,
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
        timestamp = int(
            datetime.strptime(date, "%Y%m%d")
            .replace(hour=12, tzinfo=timezone.utc)
            .timestamp() * 1000
        )
        return [Candle(
            pair=pair,
            interval=interval,
            open=Decimal("100"),
            high=Decimal("101"),
            low=Decimal("99"),
            close=Decimal("100.5"),
            volume=Decimal("10"),
            timestamp=timestamp,
        )]


class FakeMarketDataProcessor:
    def __init__(self):
        self.repository = self
        self.persisted = {}

    async def ingest_candles(self, candles, *, source):
        assert source == "rest_historical"
        for candle in candles:
            self.persisted.setdefault(
                (candle.pair, candle.interval), set()
            ).add(int(candle.timestamp))
        return SimpleNamespace(
            accepted=len(candles),
            duplicates=0,
            stale=0,
            out_of_order=0,
            future_timestamp=0,
        )

    async def get_persisted_candle_timestamps(
        self, *, pair, interval, timestamps_ms
    ):
        stored = self.persisted.get((pair, interval), set())
        return set(timestamps_ms).intersection(stored)

    async def get_persisted_candle_timestamp_sets(self, *, checkpoints):
        result = {}
        for item in checkpoints:
            key = (item["pair"], item["interval"])
            expected = set(item["expected_timestamps_ms"])
            result[key] = (
                result.get(key, set())
                | expected.intersection(self.persisted.get(key, set()))
            )
        return result

    async def list_persisted_candle_timestamps_for_range(
        self, *, pair, interval, start_timestamp_ms, end_timestamp_ms
    ):
        return {
            value for value in self.persisted.get((pair, interval), set())
            if start_timestamp_ms <= value < end_timestamp_ms
        }


class TwoCandleBitbankClient:
    async def get_candlesticks(self, pair, interval, *, date):
        start = int(
            datetime.strptime(date, "%Y%m%d")
            .replace(hour=12, tzinfo=timezone.utc)
            .timestamp() * 1000
        )
        return [
            Candle(
                pair=pair, interval=interval,
                open=Decimal("100"), high=Decimal("101"),
                low=Decimal("99"), close=Decimal("100.5"),
                volume=Decimal("10"), timestamp=start + offset,
            )
            for offset in (0, 60_000)
        ]


@pytest.mark.asyncio
@pytest.mark.parametrize("persisted_offsets", [(), (0,), (0, 120_000)])
async def test_completed_checkpoint_detects_missing_partial_or_same_count_wrong_timestamp_set(
    persisted_offsets,
):
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    processor = FakeMarketDataProcessor()
    client = TwoCandleBitbankClient()
    task_date = date(2026, 12, 3)
    task = ("btc_jpy", task_date, "1min")
    name = backfill_task_job_name(*task)
    start = int(
        datetime.combine(task_date, datetime.min.time(), tzinfo=timezone.utc)
        .replace(hour=12).timestamp() * 1000
    )
    expected = {start, start + 60_000}
    processor.persisted[(task[0], task[2])] = {
        start + offset for offset in persisted_offsets
    }
    fingerprint = backfill_timestamp_fingerprint(expected)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        assert await repository.claim_scheduler_job(
            job_name=name, now_ms=NOW, interval_ms=15 * 60 * 1000
        )
        await repository.complete_scheduler_job(
            job_name=name, now_ms=NOW + 1, success=True, state="completed"
        )
        await repository.save_backfill_checkpoint(
            job_name=name,
            fingerprint_version=fingerprint["fingerprint_version"],
            expected_count=fingerprint["expected_count"],
            timestamp_digest=fingerprint["timestamp_digest"],
            expected_timestamps_ms=fingerprint["expected_timestamps_ms"],
            updated_at_ms=NOW + 1,
        )

        result = await run_resumable_backfill_tasks(
            repository, client, processor, [task],
            now_ms=NOW + 15 * 60 * 1000 + 2, max_tasks=1,
        )

        assert result["tasks_skipped_completed"] == 0
        assert result["tasks_attempted"] == 1
        assert result["tasks_completed"] == 1
        assert expected.issubset(processor.persisted[(task[0], task[2])])
        updated = (await repository.get_backfill_checkpoints(job_names=[name]))[name]
        assert updated["expected_count"] == 2
        assert updated["timestamp_digest"] == fingerprint["timestamp_digest"]
    finally:
        await repository.close()


def test_backfill_timestamp_fingerprint_is_order_independent_and_deduplicates():
    assert backfill_timestamp_fingerprint([3000, 1000, 2000, 1000]) == (
        backfill_timestamp_fingerprint([1000, 2000, 3000])
    )


@pytest.mark.asyncio
async def test_retry_after_ingest_before_checkpoint_write_is_idempotent():
    class FailCheckpointOnceRepository(SQLAlchemyPaperLedgerRepository):
        def __init__(self, database_url):
            super().__init__(database_url)
            self.fail_checkpoint_once = True

        async def save_backfill_checkpoint(self, **kwargs):
            if self.fail_checkpoint_once:
                self.fail_checkpoint_once = False
                raise RuntimeError("simulated checkpoint write interruption")
            await super().save_backfill_checkpoint(**kwargs)

    repository = FailCheckpointOnceRepository("sqlite+aiosqlite:///:memory:")
    processor = FakeMarketDataProcessor()
    client = TwoCandleBitbankClient()
    task_date = date(2026, 12, 3)
    task = ("sol_jpy", task_date, "1min")
    name = backfill_task_job_name(*task)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        first = await run_resumable_backfill_tasks(
            repository, client, processor, [task], now_ms=NOW + 1, max_tasks=1,
        )
        assert first["tasks_failed"] == 1
        assert processor.persisted[(task[0], task[2])]
        failed = await repository.get_scheduler_job_status(job_name=name)
        assert failed["last_state"] == "error"
        assert await repository.get_backfill_checkpoints(job_names=[name]) == {}

        second = await run_resumable_backfill_tasks(
            repository, client, processor, [task],
            now_ms=NOW + 15 * 60 * 1000 + 2, max_tasks=1,
        )
        assert second["tasks_completed"] == 1
        assert second["tasks_failed"] == 0
        assert len(processor.persisted[(task[0], task[2])]) == 2
        checkpoint = (await repository.get_backfill_checkpoints(job_names=[name]))[name]
        assert checkpoint["expected_count"] == 2
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_legacy_completed_checkpoint_with_positive_rows_is_reconciled_not_skipped():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    processor = FakeMarketDataProcessor()
    client = TwoCandleBitbankClient()
    task_date = date(2026, 12, 3)
    task = ("eth_jpy", task_date, "5min")
    name = backfill_task_job_name(*task)
    start = int(
        datetime.combine(task_date, datetime.min.time(), tzinfo=timezone.utc)
        .replace(hour=12).timestamp() * 1000
    )
    processor.persisted[(task[0], task[2])] = {start}

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        assert await repository.claim_scheduler_job(
            job_name=name, now_ms=NOW, interval_ms=15 * 60 * 1000
        )
        await repository.complete_scheduler_job(
            job_name=name, now_ms=NOW + 1, success=True, state="completed"
        )

        result = await run_resumable_backfill_tasks(
            repository, client, processor, [task],
            now_ms=NOW + 15 * 60 * 1000 + 2, max_tasks=1,
        )

        assert result["tasks_skipped_completed"] == 0
        assert result["tasks_attempted"] == 1
        assert result["tasks_completed"] == 1
        checkpoint = (await repository.get_backfill_checkpoints(job_names=[name]))[name]
        assert checkpoint["expected_count"] == 2
    finally:
        await repository.close()


async def seed_verified_checkpoint(repository, processor, task, *, now_ms=NOW):
    pair, task_date, interval = task
    timestamp = int(
        datetime.combine(task_date, datetime.min.time(), tzinfo=timezone.utc)
        .replace(hour=12).timestamp() * 1000
    )
    processor.persisted.setdefault((pair, interval), set()).add(timestamp)
    fingerprint = backfill_timestamp_fingerprint({timestamp})
    await repository.save_backfill_checkpoint(
        job_name=backfill_task_job_name(*task),
        fingerprint_version=fingerprint["fingerprint_version"],
        expected_count=fingerprint["expected_count"],
        timestamp_digest=fingerprint["timestamp_digest"],
        expected_timestamps_ms=fingerprint["expected_timestamps_ms"],
        updated_at_ms=now_ms,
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
        await seed_verified_checkpoint(
            repository, processor, completed_task, now_ms=NOW + 1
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



@pytest.mark.asyncio
async def test_previously_completed_task_is_retried_when_persisted_candle_coverage_is_missing():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()

    class MissingPersistedCoverage:
        repository = SimpleNamespace(
            count_candle_events_for_range=lambda **kwargs: None
        )

    async def count_missing(**kwargs):
        return 0

    MissingPersistedCoverage.repository.count_candle_events_for_range = count_missing

    processor = FakeMarketDataProcessor()
    processor.repository = MissingPersistedCoverage.repository
    today = date(2026, 12, 4)
    task = ("xrp_jpy", today - timedelta(days=1), "5min")
    name = backfill_task_job_name(*task)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        assert await repository.claim_scheduler_job(
            job_name=name,
            now_ms=NOW,
            interval_ms=15 * 60 * 1000,
        )
        await repository.complete_scheduler_job(
            job_name=name,
            now_ms=NOW + 1,
            success=True,
            state="completed",
        )

        result = await run_resumable_backfill_tasks(
            repository,
            client,
            processor,
            [task],
            now_ms=NOW + 15 * 60 * 1000 + 2,
            max_tasks=1,
        )

        assert result["tasks_skipped_completed"] == 0
        assert result["tasks_attempted"] == 1
        assert result["tasks_partial"] == 1
        status = await repository.get_scheduler_job_status(job_name=name)
        assert status["last_state"] == "partial"
        assert "Persisted candle coverage shortfall" in status["last_error"]
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_backfill_requires_exact_persisted_timestamps_not_only_daily_count():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()

    async def same_daily_count(**kwargs):
        return 1

    async def no_exact_timestamps(**kwargs):
        return set()

    processor = FakeMarketDataProcessor()
    processor.repository = SimpleNamespace(
        count_candle_events_for_range=same_daily_count,
        get_persisted_candle_timestamps=no_exact_timestamps,
    )
    task_date = date(2026, 12, 3)
    task = ("btc_jpy", task_date, "1min")
    name = backfill_task_job_name(*task)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        result = await run_resumable_backfill_tasks(
            repository, client, processor, [task], now_ms=NOW + 1, max_tasks=1,
        )

        assert result["tasks_partial"] == 1
        status = await repository.get_scheduler_job_status(job_name=name)
        assert status["last_state"] == "partial"
        assert "timestamp gap" in status["last_error"]
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_backfill_does_not_ingest_candles_outside_requested_pair_scope():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()

    class WrongPairClient:
        async def get_candlesticks(self, pair, interval, *, date):
            candles = await client.get_candlesticks(pair, interval, date=date)
            return [candles[0].model_copy(update={"pair": "eth_jpy"})]

    class RecordingProcessor(FakeMarketDataProcessor):
        def __init__(self):
            self.ingest_calls = 0

        async def ingest_candles(self, candles, *, source):
            self.ingest_calls += 1
            return await super().ingest_candles(candles, source=source)

    processor = RecordingProcessor()
    task_date = date(2026, 12, 3)
    task = ("btc_jpy", task_date, "1min")
    name = backfill_task_job_name(*task)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        result = await run_resumable_backfill_tasks(
            repository,
            WrongPairClient(),
            processor,
            [task],
            now_ms=NOW + 1,
            max_tasks=1,
        )

        assert result["tasks_partial"] == 1
        assert processor.ingest_calls == 0
        status = await repository.get_scheduler_job_status(job_name=name)
        assert status["last_state"] == "partial"
        assert "did not match" in status["last_error"]
    finally:
        await repository.close()



def test_parse_backfill_task_job_name_recovers_old_pair_and_date():
    assert parse_backfill_task_job_name(
        "candle-bf-bat-jpy-20261126-5min"
    ) == ("bat_jpy", date(2026, 11, 26), "5min")
    assert parse_backfill_task_job_name("candle-bf-bat-jpy-20260230-5min") is None
    assert parse_backfill_task_job_name("unrelated-job") is None


@pytest.mark.asyncio
async def test_completed_backfill_tasks_are_skipped_only_when_timestamp_fingerprint_matches():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()
    processor = FakeMarketDataProcessor()
    today = date(2026, 12, 4)
    pairs = [
        "ada_jpy", "avax_jpy", "btc_jpy", "doge_jpy",
        "eth_jpy", "link_jpy", "xrp_jpy",
    ]
    tasks = [(pair, today - timedelta(days=1), "1min") for pair in pairs]
    batch_calls = []

    class TrackingRepository:
        async def get_persisted_candle_timestamps(self, **kwargs):
            return await processor.get_persisted_candle_timestamps(**kwargs)

        async def get_persisted_candle_timestamp_sets(self, **kwargs):
            batch_calls.append(kwargs)
            return await processor.get_persisted_candle_timestamp_sets(**kwargs)

    processor.repository = TrackingRepository()

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        for task in tasks:
            name = backfill_task_job_name(*task)
            assert await repository.claim_scheduler_job(
                job_name=name, now_ms=NOW, interval_ms=15 * 60 * 1000
            )
            await repository.complete_scheduler_job(
                job_name=name, now_ms=NOW + 1, success=True, state="completed"
            )
            await seed_verified_checkpoint(repository, processor, task)

        result = await run_resumable_backfill_tasks(
            repository, client, processor, tasks, now_ms=NOW + 2, max_tasks=3
        )

        assert len(batch_calls) == 3
        assert [len(call["checkpoints"]) for call in batch_calls] == [3, 3, 1]
        assert result["tasks_skipped_completed"] == 7
        assert result["tasks_attempted"] == 0
        assert client.calls == []
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_backfill_does_not_run_daily_coverage_aggregate_for_never_attempted_tasks():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()
    task_date = date(2026, 12, 3)
    task = ("btc_jpy", task_date, "1min")
    coverage_calls = []

    class CoverageRepository:
        async def count_candle_events_by_utc_day(self, **kwargs):
            coverage_calls.append(kwargs)
            return {}

        async def get_persisted_candle_timestamps(self, **kwargs):
            return set(kwargs["timestamps_ms"])

    processor = FakeMarketDataProcessor()
    processor.repository = CoverageRepository()

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        result = await run_resumable_backfill_tasks(
            repository, client, processor, [task], now_ms=NOW + 1, max_tasks=1
        )
        assert coverage_calls == []
        assert result["tasks_attempted"] == 1
        assert result["tasks_completed"] == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_legacy_completed_task_retries_and_exact_timestamp_verification_succeeds():
    from sqlalchemy.exc import OperationalError

    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()
    processor = FakeMarketDataProcessor()
    task_date = date(2026, 12, 3)
    task = ("btc_jpy", task_date, "1min")
    name = backfill_task_job_name(*task)

    class CoverageRepository:
        async def count_candle_events_by_utc_day(self, **kwargs):
            raise OperationalError(
                "coverage aggregate",
                {},
                RuntimeError("canceling statement due to statement timeout"),
            )

        async def get_persisted_candle_timestamps(self, *, timestamps_ms, **kwargs):
            return set(timestamps_ms)

    processor.repository = CoverageRepository()

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        assert await repository.claim_scheduler_job(
            job_name=name, now_ms=NOW, interval_ms=15 * 60 * 1000
        )
        await repository.complete_scheduler_job(
            job_name=name, now_ms=NOW + 1, success=True, state="completed"
        )

        result = await run_resumable_backfill_tasks(
            repository, client, processor, [task], now_ms=NOW + 15 * 60 * 1000 + 2, max_tasks=1
        )

        assert result["tasks_attempted"] == 1
        assert result["tasks_completed"] == 1
        assert result["tasks_partial"] == 0
        assert len(client.calls) == 1
        status = await repository.get_scheduler_job_status(job_name=name)
        assert status["last_state"] == "completed"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_legacy_completed_task_with_empty_exchange_response_is_not_falsely_verified():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    processor = FakeMarketDataProcessor()

    class EmptyHistoricalClient:
        async def get_candlesticks(self, pair, interval, *, date):
            return []

    task_date = date(2026, 12, 3)
    task = ("btc_jpy", task_date, "1min")
    name = backfill_task_job_name(*task)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        assert await repository.claim_scheduler_job(
            job_name=name, now_ms=NOW, interval_ms=15 * 60 * 1000
        )
        await repository.complete_scheduler_job(
            job_name=name, now_ms=NOW + 1, success=True, state="completed"
        )

        result = await run_resumable_backfill_tasks(
            repository,
            EmptyHistoricalClient(),
            processor,
            [task],
            now_ms=NOW + 15 * 60 * 1000 + 2,
            max_tasks=1,
        )

        assert result["tasks_skipped_completed"] == 0
        assert result["tasks_attempted"] == 1
        assert result["tasks_empty"] == 1
        status = await repository.get_scheduler_job_status(job_name=name)
        assert status["last_state"] == "empty"
        assert await repository.get_backfill_checkpoints(job_names=[name]) == {}
    finally:
        await repository.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "mutation",
    ["wrong_interval", "outside_utc_day", "duplicate_timestamp", "invalid_timestamp"],
)
async def test_malformed_historical_response_never_creates_checkpoint(mutation):
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    processor = FakeMarketDataProcessor()
    base_client = TwoCandleBitbankClient()

    class MalformedHistoricalClient:
        async def get_candlesticks(self, pair, interval, *, date):
            candles = await base_client.get_candlesticks(pair, interval, date=date)
            if mutation == "wrong_interval":
                return [candles[0].model_copy(update={"interval": "5min"})]
            if mutation == "outside_utc_day":
                return [candles[0].model_copy(update={"timestamp": candles[0].timestamp + 86_400_000})]
            if mutation == "duplicate_timestamp":
                return [candles[0], candles[0].model_copy()]
            if mutation == "invalid_timestamp":
                return [candles[0].model_copy(update={"timestamp": "not-a-timestamp"})]
            raise AssertionError("Unknown malformed-response fixture")

    task_date = date(2026, 12, 3)
    task = ("btc_jpy", task_date, "1min")
    name = backfill_task_job_name(*task)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        result = await run_resumable_backfill_tasks(
            repository,
            MalformedHistoricalClient(),
            processor,
            [task],
            now_ms=NOW + 1,
            max_tasks=1,
        )

        assert result["tasks_partial"] == 1
        assert result["tasks_completed"] == 0
        assert processor.persisted == {}
        assert await repository.get_backfill_checkpoints(job_names=[name]) == {}
        status = await repository.get_scheduler_job_status(job_name=name)
        assert status["last_state"] == "partial"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_crash_after_claim_before_ingest_recovers_only_after_stale_timeout():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    processor = FakeMarketDataProcessor()
    client = FlakyBitbankClient()
    task_date = date(2026, 12, 3)
    task = ("btc_jpy", task_date, "1min")
    name = backfill_task_job_name(*task)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )

        # Simulate a worker process dying immediately after claiming the task,
        # before it fetches or ingests any exchange candles.
        assert await repository.claim_scheduler_job(
            job_name=name,
            now_ms=NOW,
            interval_ms=15 * 60 * 1000,
            stale_timeout_ms=5 * 60 * 1000,
        )
        running = await repository.get_scheduler_job_status(job_name=name)
        assert running["last_state"] == "running"
        assert await repository.get_backfill_checkpoints(job_names=[name]) == {}

        too_early = await run_resumable_backfill_tasks(
            repository,
            client,
            processor,
            [task],
            now_ms=NOW + 4 * 60 * 1000,
            max_tasks=1,
        )
        assert too_early["tasks_attempted"] == 0
        assert too_early["tasks_deferred"] == 1
        assert client.calls == []
        assert processor.persisted == {}

        recovered = await run_resumable_backfill_tasks(
            repository,
            client,
            processor,
            [task],
            now_ms=NOW + 5 * 60 * 1000 + 1,
            max_tasks=1,
        )
        assert recovered["tasks_attempted"] == 1
        assert recovered["tasks_completed"] == 1
        assert recovered["tasks_failed"] == 0
        assert len(client.calls) == 1
        assert processor.persisted[(task[0], task[2])]
        checkpoint = (await repository.get_backfill_checkpoints(job_names=[name]))[name]
        assert checkpoint["expected_count"] == 1
        status = await repository.get_scheduler_job_status(job_name=name)
        assert status["last_state"] == "completed"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_ambiguous_historical_unavailable_error_remains_retryable_not_checkpointed():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    processor = FakeMarketDataProcessor()
    successful_client = TwoCandleBitbankClient()
    task_date = date(2026, 12, 3)
    task = ("btc_jpy", task_date, "1min")
    name = backfill_task_job_name(*task)

    class TemporarilyUnavailableThenRecoveredClient:
        def __init__(self):
            self.calls = 0

        async def get_candlesticks(self, pair, interval, *, date):
            self.calls += 1
            if self.calls == 1:
                # Bitbank's generic 404/code-10000 response does not prove
                # that this pair/date is permanently outside historical coverage.
                raise RuntimeError(
                    "Bitbank HTTP 404; success=0; data.code=10000"
                )
            return await successful_client.get_candlesticks(
                pair, interval, date=date
            )

    client = TemporarilyUnavailableThenRecoveredClient()

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )

        first = await run_resumable_backfill_tasks(
            repository, client, processor, [task],
            now_ms=NOW + 1, max_tasks=1,
        )
        assert first["tasks_failed"] == 1
        assert first["tasks_completed"] == 0
        assert processor.persisted == {}
        assert await repository.get_backfill_checkpoints(job_names=[name]) == {}
        failed = await repository.get_scheduler_job_status(job_name=name)
        assert failed["last_state"] == "error"

        before_cooldown = await run_resumable_backfill_tasks(
            repository, client, processor, [task],
            now_ms=NOW + 15 * 60 * 1000, max_tasks=1,
        )
        assert before_cooldown["tasks_attempted"] == 0
        assert before_cooldown["tasks_deferred"] == 1
        assert client.calls == 1

        recovered = await run_resumable_backfill_tasks(
            repository, client, processor, [task],
            now_ms=NOW + 15 * 60 * 1000 + 2, max_tasks=1,
        )
        assert recovered["tasks_completed"] == 1
        assert recovered["tasks_failed"] == 0
        assert client.calls == 2
        assert processor.persisted[(task[0], task[2])]
        assert name in await repository.get_backfill_checkpoints(job_names=[name])
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_checkpoint_schema_initialization_is_idempotent_and_preserves_saved_rows():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    task_name = backfill_task_job_name("btc_jpy", date(2026, 12, 3), "1min")
    timestamps = [NOW + 60_000, NOW + 120_000]
    fingerprint = backfill_timestamp_fingerprint(timestamps)

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        await repository.save_backfill_checkpoint(
            job_name=task_name,
            fingerprint_version=1,
            expected_count=fingerprint["expected_count"],
            timestamp_digest=fingerprint["timestamp_digest"],
            expected_timestamps_ms=timestamps,
            updated_at_ms=NOW + 1,
        )

        # Simulate an application restart: metadata initialization runs again.
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW + 2,
        )
        saved = await repository.get_backfill_checkpoints(job_names=[task_name])
        assert saved[task_name]["expected_count"] == 2
        assert saved[task_name]["timestamp_digest"] == fingerprint["timestamp_digest"]
        assert saved[task_name]["expected_timestamps_ms"] == sorted(timestamps)
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_deployed_budget_12_services_rolling_129_task_universe_without_retry_starvation():
    """Model repeated five-minute invocations using the deployed max_tasks=12 budget."""
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()
    processor = FakeMarketDataProcessor()
    task_date = date(2026, 12, 8)
    pairs = [f"asset{index:02d}_jpy" for index in range(43)]
    intervals = ("1min", "5min", "15min")
    tasks = [
        (pair, task_date, interval)
        for pair in pairs
        for interval in intervals
    ]
    first_task = tasks[0]
    client.fail_once_for.add((
        first_task[0], first_task[2], first_task[1].strftime("%Y%m%d")
    ))

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )

        cycle_results = []
        retry_cycle = None
        for cycle in range(1, 12):
            result = await run_resumable_backfill_tasks(
                repository,
                client,
                processor,
                tasks,
                now_ms=NOW + cycle * 5 * 60 * 1000,
                max_tasks=12,
            )
            cycle_results.append(result)
            if client.calls.count((
                first_task[0], first_task[2], first_task[1].strftime("%Y%m%d")
            )) > 1:
                retry_cycle = cycle
                break

        assert len(tasks) == 129
        assert cycle_results[0]["tasks_attempted"] == 12
        assert cycle_results[0]["tasks_failed"] == 1
        assert retry_cycle == 11
        assert client.calls.count((
            first_task[0], first_task[2], first_task[1].strftime("%Y%m%d")
        )) == 2
        assert all(
            result["tasks_attempted"] <= 12 for result in cycle_results
        )
        assert sum(result["tasks_completed"] for result in cycle_results) == 129
        assert cycle_results[-1]["tasks_failed"] == 0
        assert cycle_results[-1]["tasks_completed"] == 10
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_backfill_fairness_telemetry_is_bounded_and_does_not_change_priority():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    client = FlakyBitbankClient()
    processor = FakeMarketDataProcessor()
    task_date = date(2026, 12, 3)
    cooldown_task = ("btc_jpy", date(2026, 12, 2), "1min")
    eligible_retry_task = ("eth_jpy", task_date, "5min")
    never_attempted_tasks = [
        ("xrp_jpy", task_date, "15min"),
        ("ada_jpy", task_date, "1min"),
        ("doge_jpy", task_date, "5min"),
        ("link_jpy", task_date, "15min"),
        ("ltc_jpy", task_date, "1min"),
        ("sol_jpy", task_date, "5min"),
    ]
    tasks = [cooldown_task, eligible_retry_task, *never_attempted_tasks]

    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW,
        )
        for task, age_ms in (
            (cooldown_task, 3 * 60 * 1000),
            (eligible_retry_task, 20 * 60 * 1000),
        ):
            name = backfill_task_job_name(*task)
            started_at = NOW - age_ms
            assert await repository.claim_scheduler_job(
                job_name=name,
                now_ms=started_at,
                interval_ms=15 * 60 * 1000,
                stale_timeout_ms=5 * 60 * 1000,
            )
            await repository.complete_scheduler_job(
                job_name=name,
                now_ms=started_at + 1,
                success=False,
                state="error",
                error="synthetic retry fixture",
            )

        result = await run_resumable_backfill_tasks(
            repository,
            client,
            processor,
            tasks,
            now_ms=NOW,
            max_tasks=1,
        )

        assert result["pending_tasks_before_cycle"] == 8
        assert result["never_attempted_tasks"] == 6
        assert result["retry_eligible_tasks"] == 1
        assert result["retry_not_yet_claimable_tasks"] == 1
        assert result["oldest_pending_task_historical_age_ms"] > 0
        assert result["oldest_pending_task_key"] == backfill_task_job_name(
            *cooldown_task
        )
        expected_sample = [
            backfill_task_job_name(*task) for task in never_attempted_tasks[:5]
        ]
        assert result["pending_task_key_sample"] == expected_sample
        assert len(result["pending_task_key_sample"]) == 5
        assert backfill_task_job_name(*never_attempted_tasks[5]) not in (
            result["pending_task_key_sample"]
        )
        assert result["tasks_attempted"] == 1
        assert result["budget_exhausted"] is True
        assert result["unvisited_tasks"] == 7
        # The original never-attempted-first ordering is unchanged.
        assert client.calls == [(
            never_attempted_tasks[0][0],
            never_attempted_tasks[0][2],
            task_date.strftime("%Y%m%d"),
        )]
    finally:
        await repository.close()
