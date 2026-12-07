import asyncio
from types import SimpleNamespace

import pytest

from sanny_crypto.paper.scheduler import LEASE_NAME, PaperPositionScheduler
from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository

NOW = 1_800_000_000_000


class FakePositionManager:
    def __init__(self):
        self.calls = 0
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def manage_positions(self, *, now_ms=None):
        self.calls += 1
        self.started.set()
        await self.release.wait()
        return {
            "generated_at_ms": now_ms,
            "checked_positions": 0,
            "holding_count": 0,
            "exited_count": 0,
            "blocked_count": 0,
            "actions": [],
        }


@pytest.mark.asyncio
async def test_worker_lease_allows_only_one_concurrent_owner_across_repositories(tmp_path):
    database_url = f"sqlite+aiosqlite:///{tmp_path / 'paper-worker-lease.db'}"
    first = SQLAlchemyPaperLedgerRepository(database_url)
    second = SQLAlchemyPaperLedgerRepository(database_url)
    try:
        await first.initialize(now_ms=NOW)
        await second.initialize(now_ms=NOW)
        results = await asyncio.gather(
            first.claim_worker_lease(
                lease_name=LEASE_NAME, owner_id="worker-a",
                now_ms=NOW, lease_duration_ms=180_000,
            ),
            second.claim_worker_lease(
                lease_name=LEASE_NAME, owner_id="worker-b",
                now_ms=NOW, lease_duration_ms=180_000,
            ),
        )
        assert sorted(results) == [False, True]
        lease = await first.get_worker_lease(lease_name=LEASE_NAME)
        assert lease["owner_id"] in {"worker-a", "worker-b"}
        assert lease["lease_until_ms"] == NOW + 180_000
    finally:
        await first.close()
        await second.close()


@pytest.mark.asyncio
async def test_expired_worker_lease_can_be_reclaimed_but_old_owner_cannot_release_it(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-expired-lease.db'}"
    )
    try:
        await repository.initialize(now_ms=NOW)
        assert await repository.claim_worker_lease(
            lease_name=LEASE_NAME, owner_id="old-worker",
            now_ms=NOW, lease_duration_ms=180_000,
        )
        assert await repository.claim_worker_lease(
            lease_name=LEASE_NAME, owner_id="new-worker",
            now_ms=NOW + 180_001, lease_duration_ms=180_000,
        )
        assert not await repository.release_worker_lease(
            lease_name=LEASE_NAME, owner_id="old-worker", now_ms=NOW + 180_002,
        )
        lease = await repository.get_worker_lease(lease_name=LEASE_NAME)
        assert lease["owner_id"] == "new-worker"
        assert await repository.renew_worker_lease(
            lease_name=LEASE_NAME, owner_id="new-worker",
            now_ms=NOW + 180_003, lease_duration_ms=180_000,
        )
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_scheduler_status_snapshot_reads_lease_and_job_in_one_select(tmp_path):
    from sqlalchemy import event

    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'scheduler-status-snapshot.db'}"
    )
    try:
        await repository.initialize(now_ms=NOW)
        assert await repository.claim_worker_lease(
            lease_name=LEASE_NAME,
            owner_id="status-worker",
            now_ms=NOW,
            lease_duration_ms=180_000,
        )
        assert await repository.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW + 1,
            interval_ms=60_000,
        )

        statements = []

        def count_selects(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().upper().startswith(("SELECT", "WITH")):
                statements.append(statement)

        event.listen(repository.engine.sync_engine, "before_cursor_execute", count_selects)
        try:
            snapshot = await repository.get_scheduler_status_snapshot(
                lease_name=LEASE_NAME,
                job_name="autonomous-paper-entry",
            )
        finally:
            event.remove(repository.engine.sync_engine, "before_cursor_execute", count_selects)

        assert len(statements) == 1
        assert snapshot["lease"] == {
            "owner_id": "status-worker",
            "lease_until_ms": NOW + 180_000,
        }
        assert snapshot["job"]["last_started_at_ms"] == NOW + 1
        assert snapshot["job"]["last_state"] == "running"

        missing = await repository.get_scheduler_status_snapshot(
            lease_name="missing-lease",
            job_name="missing-job",
        )
        assert missing == {"lease": None, "job": None}
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_scheduler_skips_tick_when_another_worker_owns_shared_lease(tmp_path):
    database_url = f"sqlite+aiosqlite:///{tmp_path / 'paper-scheduler-skip.db'}"
    repository = SQLAlchemyPaperLedgerRepository(database_url)
    other = SQLAlchemyPaperLedgerRepository(database_url)
    manager = FakePositionManager()
    try:
        await repository.initialize(now_ms=NOW)
        await other.initialize(now_ms=NOW)
        assert await other.claim_worker_lease(
            lease_name=LEASE_NAME, owner_id="external-owner",
            now_ms=NOW, lease_duration_ms=180_000,
        )
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="scheduler-a",
        )
        assert not await scheduler.run_once(now_ms=NOW)
        assert manager.calls == 0
        assert scheduler.runs_skipped_lease == 1
    finally:
        await repository.close()
        await other.close()


@pytest.mark.asyncio
async def test_scheduler_executes_under_lease_and_releases_after_manager_pass(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-scheduler-run.db'}"
    )
    manager = FakePositionManager()
    try:
        await repository.initialize(now_ms=NOW)
        manager.release.set()
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="scheduler-test",
        )
        assert await scheduler.run_once(now_ms=NOW)
        assert manager.calls == 1
        status = await scheduler.status()
        assert status.enabled is True
        assert status.running is False
        assert status.runs_completed == 1
        assert status.last_started_at_ms == NOW
        assert status.last_success_at_ms == NOW
        assert status.shared_lease_owner is None
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_scheduler_loop_resumes_after_transient_manager_failure(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-scheduler-loop.db'}"
    )

    class RecoveringManager:
        def __init__(self):
            self.calls = 0
            self.second_call = asyncio.Event()

        async def manage_positions(self, *, now_ms=None):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("temporary market-data outage")
            self.second_call.set()
            return {
                "generated_at_ms": now_ms,
                "checked_positions": 0,
                "holding_count": 0,
                "exited_count": 0,
                "blocked_count": 0,
                "actions": [],
            }

    manager = RecoveringManager()
    try:
        await repository.initialize(now_ms=NOW)
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            interval_seconds=1,
            lease_seconds=3,
            owner_id="scheduler-recovery",
        )
        stop = asyncio.Event()
        task = asyncio.create_task(scheduler.run_forever(stop))
        await asyncio.wait_for(manager.second_call.wait(), timeout=3)
        # The continuous worker remains running between management passes.
        running_status = await scheduler.status()
        assert running_status.running is True
        stop.set()
        await asyncio.wait_for(task, timeout=2)
        status = await scheduler.status()
        assert manager.calls >= 2
        assert status.last_error is None
        assert status.runs_completed >= 2
        assert status.running is False
        assert status.shared_lease_owner is None
    finally:
        await repository.close()


def test_scheduler_rejects_lease_shorter_than_three_poll_intervals():
    with pytest.raises(ValueError, match="three times"):
        PaperPositionScheduler(
            paper_ledger_repository=object(),
            paper_position_manager=object(),
            interval_seconds=15,
            lease_seconds=30,
        )



@pytest.mark.asyncio
async def test_scheduler_renews_lease_while_management_pass_is_running(tmp_path):
    import time

    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-scheduler-heartbeat.db'}"
    )

    class SlowManager:
        def __init__(self):
            self.started = asyncio.Event()
            self.finish = asyncio.Event()

        async def manage_positions(self, *, now_ms=None):
            self.started.set()
            await self.finish.wait()
            return {
                "generated_at_ms": now_ms,
                "checked_positions": 0,
                "holding_count": 0,
                "exited_count": 0,
                "blocked_count": 0,
                "actions": [],
            }

    manager = SlowManager()
    try:
        await repository.initialize(now_ms=int(time.time() * 1000))
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            interval_seconds=1,
            lease_seconds=3,
            owner_id="heartbeat-worker",
        )
        task = asyncio.create_task(scheduler.run_once())
        await asyncio.wait_for(manager.started.wait(), timeout=2)
        await asyncio.sleep(1.2)

        current_ms = int(time.time() * 1000)
        lease = await repository.get_worker_lease(lease_name=LEASE_NAME)
        assert lease["lease_until_ms"] > current_ms + 1500
        assert not await repository.claim_worker_lease(
            lease_name=LEASE_NAME,
            owner_id="competing-worker",
            now_ms=current_ms,
            lease_duration_ms=3000,
        )

        manager.finish.set()
        assert await asyncio.wait_for(task, timeout=2)
        final_lease = await repository.get_worker_lease(lease_name=LEASE_NAME)
        assert final_lease["owner_id"] is None
    finally:
        manager.finish.set()
        if "task" in locals() and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await repository.close()


@pytest.mark.asyncio
async def test_scheduler_job_interval_is_persistent_across_repository_restart(tmp_path):
    database_url = f"sqlite+aiosqlite:///{tmp_path / 'paper-auto-entry-cadence.db'}"
    first = SQLAlchemyPaperLedgerRepository(database_url)
    await first.initialize(now_ms=NOW)
    try:
        assert await first.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW,
            interval_ms=3_600_000,
        )
        assert not await first.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW + 3_599_999,
            interval_ms=3_600_000,
        )
        await first.complete_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW + 1000,
            success=True,
            state="no_trade",
        )
    finally:
        await first.close()

    second = SQLAlchemyPaperLedgerRepository(database_url)
    try:
        await second.initialize(now_ms=NOW + 2000)
        status = await second.get_scheduler_job_status(
            job_name="autonomous-paper-entry"
        )
        assert status["last_state"] == "no_trade"
        assert status["last_completed_at_ms"] == NOW + 1000
        assert status["last_success_at_ms"] == NOW + 1000
        assert not await second.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW + 3_599_999,
            interval_ms=3_600_000,
        )
        assert await second.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW + 3_600_000,
            interval_ms=3_600_000,
        )
    finally:
        await second.close()


@pytest.mark.asyncio
async def test_scheduler_runs_auto_entry_only_when_persistent_job_is_due(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-auto-entry-worker.db'}"
    )

    class AutoEntry:
        def __init__(self):
            self.calls = 0

        async def run_cycle(self, *, now_ms):
            from sanny_crypto.paper.models import PaperAutoEntryCycleResponse

            self.calls += 1
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
                rejection_reasons=["walk_forward_no_trade"],
            )

    manager = FakePositionManager()
    auto_entry = AutoEntry()
    try:
        await repository.initialize(now_ms=NOW)
        manager.release.set()
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=auto_entry,
            auto_entry_interval_seconds=3600,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="auto-entry-worker",
        )
        assert await scheduler.run_once(now_ms=NOW)
        assert await scheduler.run_once(now_ms=NOW + 15_000)
        assert manager.calls == 2
        assert auto_entry.calls == 1
        scheduler.last_auto_entry_result = SimpleNamespace(state="no_trade")
        status_without_assessment = await scheduler.status()
        assert status_without_assessment.last_auto_entry_model is None
        scheduler.last_auto_entry_result = SimpleNamespace(
            gemini_assessments=[{"model_used": "gemini-2.5-pro"}]
        )
        status = await scheduler.status()
        assert status.auto_entry_enabled is True
        assert status.last_auto_entry_state == "no_trade"
        assert status.last_auto_entry_success_at_ms is not None
        assert status.last_auto_entry_model == "gemini-2.5-pro"
        assert "last_auto_entry_result" not in status.model_dump()
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_manual_run_now_bypasses_hourly_cadence_with_two_minute_persistent_cooldown(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-manual-run-now.db'}"
    )

    class AutoEntry:
        def __init__(self):
            self.calls = 0

        async def run_cycle(self, *, now_ms):
            from sanny_crypto.paper.models import PaperAutoEntryCycleResponse

            self.calls += 1
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
            )

    manager = FakePositionManager()
    manager.release.set()
    auto_entry = AutoEntry()
    try:
        await repository.initialize(now_ms=NOW)
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=auto_entry,
            auto_entry_interval_seconds=3600,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="manual-run-now",
        )

        outcome = await scheduler.run_auto_entry_now()
        assert outcome["started"] is True
        assert outcome["state"] == "running"
        assert scheduler._manual_entry_task is not None
        await asyncio.wait_for(scheduler._manual_entry_task, timeout=2)
        assert auto_entry.calls == 1
        job = await repository.get_scheduler_job_status(
            job_name="autonomous-paper-entry"
        )
        assert job["last_state"] == "no_trade"

        with pytest.raises(RuntimeError, match="two minutes"):
            await scheduler.run_auto_entry_now()
        assert auto_entry.calls == 1
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_manual_run_recovers_orphaned_running_job_before_fifteen_minute_stale_timeout(tmp_path):
    import time

    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-manual-recover-running.db'}"
    )

    class AutoEntry:
        def __init__(self):
            self.calls = 0

        async def run_cycle(self, *, now_ms):
            from sanny_crypto.paper.models import PaperAutoEntryCycleResponse

            self.calls += 1
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
                rejection_reasons=["manual_recovered_orphaned_running_job"],
            )

    manager = FakePositionManager()
    manager.release.set()
    auto_entry = AutoEntry()
    now_ms = int(time.time() * 1000)
    try:
        await repository.initialize(now_ms=now_ms)
        # Simulate a previous Render process being restarted after it marked
        # the job running but before it persisted a completion or decision audit.
        assert await repository.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=now_ms - 180_000,
            interval_ms=3_600_000,
        )
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=auto_entry,
            auto_entry_interval_seconds=3600,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="manual-recover-running",
        )

        outcome = await scheduler.run_auto_entry_now()
        assert outcome["started"] is True
        assert scheduler._manual_entry_task is not None
        await asyncio.wait_for(scheduler._manual_entry_task, timeout=2)

        job = await repository.get_scheduler_job_status(
            job_name="autonomous-paper-entry"
        )
        assert auto_entry.calls == 1
        assert job["last_state"] == "no_trade"
        assert job["last_completed_at_ms"] >= job["last_started_at_ms"]
        assert job["last_error"] is None
    finally:
        if scheduler._manual_entry_task is not None and not scheduler._manual_entry_task.done():
            scheduler._manual_entry_task.cancel()
            await asyncio.gather(scheduler._manual_entry_task, return_exceptions=True)
        await repository.close()


@pytest.mark.asyncio
async def test_scheduler_marks_auto_entry_interrupted_when_shutdown_cancels_cycle(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-auto-entry-interrupted.db'}"
    )

    class WaitingAutoEntry:
        def __init__(self):
            self.started = asyncio.Event()

        async def run_cycle(self, *, now_ms):
            self.started.set()
            await asyncio.Event().wait()

    manager = FakePositionManager()
    auto_entry = WaitingAutoEntry()
    try:
        await repository.initialize(now_ms=NOW)
        manager.release.set()
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=auto_entry,
            auto_entry_interval_seconds=3600,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="auto-entry-interrupted-worker",
        )

        task = asyncio.create_task(scheduler.run_once(now_ms=NOW))
        await asyncio.wait_for(auto_entry.started.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        job = await repository.get_scheduler_job_status(
            job_name="autonomous-paper-entry"
        )
        assert job["last_state"] == "interrupted"
        assert job["last_error"] == "scheduler_shutdown_during_auto_entry"
        assert job["last_completed_at_ms"] is not None
        lease = await repository.get_worker_lease(lease_name=LEASE_NAME)
        assert lease["owner_id"] is None
    finally:
        await repository.close()



@pytest.mark.asyncio
async def test_shutdown_cancels_scheduled_tick_and_persists_interrupted_state(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-scheduled-shutdown.db'}"
    )

    class WaitingAutoEntry:
        def __init__(self):
            self.started = asyncio.Event()

        async def run_cycle(self, *, now_ms):
            self.started.set()
            await asyncio.Event().wait()

    manager = FakePositionManager()
    manager.release.set()
    auto_entry = WaitingAutoEntry()
    scheduler = None
    task = None
    stop_event = asyncio.Event()
    try:
        await repository.initialize(now_ms=NOW)
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=auto_entry,
            auto_entry_interval_seconds=3600,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="scheduled-shutdown-worker",
        )

        task = asyncio.create_task(scheduler.run_forever(stop_event))
        await asyncio.wait_for(auto_entry.started.wait(), timeout=2)
        active_tick = scheduler._active_tick_task
        assert active_tick is not None and not active_tick.done()

        stop_event.set()
        await asyncio.wait_for(scheduler.shutdown(), timeout=2)
        await asyncio.wait_for(task, timeout=2)

        job = await repository.get_scheduler_job_status(
            job_name="autonomous-paper-entry"
        )
        assert job["last_state"] == "interrupted"
        assert job["last_error"] == "scheduler_shutdown_during_auto_entry"
        assert job["last_completed_at_ms"] is not None
        assert scheduler._active_tick_task is None
        lease = await repository.get_worker_lease(lease_name=LEASE_NAME)
        assert lease["owner_id"] is None
    finally:
        if scheduler is not None:
            stop_event.set()
            await scheduler.shutdown()
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await repository.close()


@pytest.mark.asyncio
async def test_shutdown_cancels_manual_entry_and_persists_interrupted_state(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-manual-shutdown.db'}"
    )

    class WaitingAutoEntry:
        def __init__(self):
            self.started = asyncio.Event()

        async def run_cycle(self, *, now_ms):
            self.started.set()
            await asyncio.Event().wait()

    manager = FakePositionManager()
    manager.release.set()
    auto_entry = WaitingAutoEntry()
    scheduler = None
    try:
        await repository.initialize(now_ms=NOW)
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=auto_entry,
            auto_entry_interval_seconds=3600,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="manual-shutdown-worker",
        )

        outcome = await scheduler.run_auto_entry_now()
        assert outcome["started"] is True
        await asyncio.wait_for(auto_entry.started.wait(), timeout=2)
        manual_task = scheduler._manual_entry_task
        assert manual_task is not None and not manual_task.done()

        await asyncio.wait_for(scheduler.shutdown(), timeout=2)

        job = await repository.get_scheduler_job_status(
            job_name="autonomous-paper-entry"
        )
        assert job["last_state"] == "interrupted"
        assert job["last_error"] == "scheduler_shutdown_during_auto_entry"
        assert job["last_completed_at_ms"] is not None
        assert scheduler._manual_entry_task is None
        lease = await repository.get_worker_lease(lease_name=LEASE_NAME)
        assert lease["owner_id"] is None
        with pytest.raises(RuntimeError, match="shutting down"):
            await scheduler.run_auto_entry_now()
    finally:
        if scheduler is not None:
            await scheduler.shutdown()
        await repository.close()


@pytest.mark.asyncio
async def test_run_now_does_not_spawn_task_if_shutdown_starts_during_status_read(
    tmp_path, monkeypatch
):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-manual-shutdown-race.db'}"
    )
    manager = FakePositionManager()
    manager.release.set()

    class AutoEntry:
        async def run_cycle(self, *, now_ms):
            raise AssertionError("manual entry must not start after shutdown")

    scheduler = None
    try:
        await repository.initialize(now_ms=NOW)
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=AutoEntry(),
            interval_seconds=15,
            lease_seconds=180,
            owner_id="manual-shutdown-race-worker",
        )
        original_get_status = repository.get_scheduler_job_status
        status_read_started = asyncio.Event()
        release_status_read = asyncio.Event()

        async def delayed_status_read(*args, **kwargs):
            status_read_started.set()
            await release_status_read.wait()
            return await original_get_status(*args, **kwargs)

        monkeypatch.setattr(
            repository, "get_scheduler_job_status", delayed_status_read
        )
        request = asyncio.create_task(scheduler.run_auto_entry_now())
        await asyncio.wait_for(status_read_started.wait(), timeout=2)

        await scheduler.shutdown()
        release_status_read.set()
        with pytest.raises(RuntimeError, match="shutting down"):
            await asyncio.wait_for(request, timeout=2)

        assert scheduler._manual_entry_task is None
        assert manager.calls == 0
        lease = await repository.get_worker_lease(lease_name=LEASE_NAME)
        assert lease is None or lease["owner_id"] is None
    finally:
        if scheduler is not None:
            await scheduler.shutdown()
        await repository.close()


@pytest.mark.asyncio
async def test_shutdown_unblocks_run_forever_waiting_behind_manual_run(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-manual-shutdown-loop.db'}"
    )

    class WaitingAutoEntry:
        def __init__(self):
            self.started = asyncio.Event()

        async def run_cycle(self, *, now_ms):
            self.started.set()
            await asyncio.Event().wait()

    manager = FakePositionManager()
    manager.release.set()
    auto_entry = WaitingAutoEntry()
    scheduler = None
    loop_task = None
    try:
        await repository.initialize(now_ms=NOW)
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=auto_entry,
            auto_entry_interval_seconds=3600,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="manual-shutdown-loop-worker",
        )

        await scheduler.run_auto_entry_now()
        await asyncio.wait_for(auto_entry.started.wait(), timeout=2)
        stop_event = asyncio.Event()
        loop_task = asyncio.create_task(scheduler.run_forever(stop_event))
        await asyncio.sleep(0.05)
        assert not loop_task.done()

        stop_event.set()
        await asyncio.wait_for(scheduler.shutdown(), timeout=2)
        await asyncio.wait_for(loop_task, timeout=2)

        job = await repository.get_scheduler_job_status(
            job_name="autonomous-paper-entry"
        )
        assert job["last_state"] == "interrupted"
        assert job["last_error"] == "scheduler_shutdown_during_auto_entry"
        lease = await repository.get_worker_lease(lease_name=LEASE_NAME)
        assert lease["owner_id"] is None
        assert scheduler._running is False
        assert scheduler._pass_active is False
        assert manager.calls == 1
    finally:
        if scheduler is not None:
            await scheduler.shutdown()
        if loop_task is not None and not loop_task.done():
            loop_task.cancel()
            await asyncio.gather(loop_task, return_exceptions=True)
        await repository.close()


@pytest.mark.asyncio
async def test_shadow_tracking_does_not_block_position_or_hourly_entry_scheduler(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-shadow-nonblocking.db'}"
    )
    manager = FakePositionManager()
    manager.release.set()

    class BlockingShadowTracker:
        def __init__(self):
            self.calls = 0
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def process_pending(self, *, now_ms):
            self.calls += 1
            self.started.set()
            await self.release.wait()

    class AutoEntry:
        def __init__(self):
            self.calls = 0

        async def run_cycle(self, *, now_ms):
            self.calls += 1
            return SimpleNamespace(state="no_trade")

    shadow = BlockingShadowTracker()
    auto_entry = AutoEntry()
    try:
        await repository.initialize(now_ms=NOW)
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=auto_entry,
            paper_shadow_trade_tracker=shadow,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="shadow-nonblocking-test",
        )

        assert await asyncio.wait_for(scheduler.run_once(now_ms=NOW), timeout=2)
        await asyncio.wait_for(shadow.started.wait(), timeout=1)
        assert manager.calls == 1
        assert auto_entry.calls == 1
        assert not shadow.release.is_set()

        # The next position pass also completes even though the previous markout
        # query is still blocked, and it does not start an overlapping query.
        assert await asyncio.wait_for(
            scheduler.run_once(now_ms=NOW + 15_000),
            timeout=2,
        )
        assert manager.calls == 2
        assert shadow.calls == 1
    finally:
        shadow.release.set()
        if scheduler._shadow_task is not None:
            await asyncio.gather(scheduler._shadow_task, return_exceptions=True)
        await repository.close()

@pytest.mark.asyncio
async def test_scheduler_reclaims_abandoned_auto_entry_before_hourly_cadence(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-auto-entry-recovery.db'}"
    )

    class AutoEntry:
        def __init__(self):
            self.calls = 0

        async def run_cycle(self, *, now_ms):
            from sanny_crypto.paper.models import PaperAutoEntryCycleResponse

            self.calls += 1
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
                rejection_reasons=["recovered_cycle_completed"],
            )

    manager = FakePositionManager()
    manager.release.set()
    auto_entry = AutoEntry()
    try:
        await repository.initialize(now_ms=NOW)
        assert await repository.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=NOW,
            interval_ms=3_600_000,
        )

        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            paper_auto_entry_service=auto_entry,
            auto_entry_interval_seconds=3600,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="recovery-worker",
        )
        recovered_at = NOW + 15 * 60 * 1000
        assert await scheduler.run_once(now_ms=recovered_at)
        assert auto_entry.calls == 1

        status = await repository.get_scheduler_job_status(
            job_name="autonomous-paper-entry"
        )
        assert status["last_started_at_ms"] == recovered_at
        assert status["last_state"] == "no_trade"
        assert status["last_success_at_ms"] is not None
        assert status["last_error"] is None
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_same_scheduler_serializes_overlapping_passes_without_losing_lease(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-scheduler-local-lock.db'}"
    )
    manager = FakePositionManager()
    try:
        await repository.initialize(now_ms=NOW)
        scheduler = PaperPositionScheduler(
            paper_ledger_repository=repository,
            paper_position_manager=manager,
            interval_seconds=15,
            lease_seconds=180,
            owner_id="same-process-owner",
        )

        first = asyncio.create_task(scheduler.run_once(now_ms=NOW))
        await asyncio.wait_for(manager.started.wait(), timeout=2)
        second = asyncio.create_task(scheduler.run_once(now_ms=NOW + 1))
        await asyncio.sleep(0.05)

        # The second task must wait locally rather than renewing/releasing the
        # same owner lease concurrently with the first task.
        assert manager.calls == 1
        assert not second.done()

        manager.release.set()
        assert await asyncio.wait_for(first, timeout=2)
        assert await asyncio.wait_for(second, timeout=2)
        assert manager.calls == 2
        assert scheduler.last_error is None
        lease = await repository.get_worker_lease(lease_name=LEASE_NAME)
        assert lease["owner_id"] is None
    finally:
        manager.release.set()
        await repository.close()
