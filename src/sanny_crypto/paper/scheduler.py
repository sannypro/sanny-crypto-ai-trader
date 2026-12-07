"""Restart-safe, database-leased paper position monitoring scheduler."""

import asyncio
import logging
import time
from uuid import uuid4

from sanny_crypto.paper.models import PaperSchedulerStatus

LOGGER = logging.getLogger(__name__)
LEASE_NAME = "paper-position-manager"
AUTO_ENTRY_STALE_TIMEOUT_MS = 15 * 60 * 1000


class PaperPositionScheduler:
    """Run periodic paper exit checks with a shared-database lease across workers."""

    def __init__(
        self,
        *,
        paper_ledger_repository,
        paper_position_manager,
        interval_seconds: int = 15,
        lease_seconds: int = 180,
        enabled: bool = True,
        owner_id: str | None = None,
        paper_auto_entry_service=None,
        paper_shadow_trade_tracker=None,
        auto_entry_interval_seconds: int = 3600,
    ) -> None:
        if interval_seconds < 1:
            raise ValueError("Paper scheduler interval must be positive.")
        if lease_seconds < 3 * interval_seconds:
            raise ValueError("Paper scheduler lease must be at least three times its interval.")
        self.paper_ledger_repository = paper_ledger_repository
        if auto_entry_interval_seconds < 600:
            raise ValueError("Autonomous paper-entry interval must be at least ten minutes.")
        self.paper_position_manager = paper_position_manager
        self.paper_auto_entry_service = paper_auto_entry_service
        self.paper_shadow_trade_tracker = paper_shadow_trade_tracker
        self.auto_entry_interval_seconds = auto_entry_interval_seconds
        self.interval_seconds = interval_seconds
        self.lease_seconds = lease_seconds
        self.enabled = enabled
        self.owner_id = owner_id or uuid4().hex
        self.last_started_at_ms: int | None = None
        self.last_completed_at_ms: int | None = None
        self.last_success_at_ms: int | None = None
        self.runs_completed = 0
        self.runs_skipped_lease = 0
        self.last_error: str | None = None
        self.last_result = None
        self.last_auto_entry_result = None
        self.last_auto_entry_error: str | None = None
        self._lease_held = False
        self._running = False  # Long-lived run_forever loop, not the current pass.
        self._pass_active = False
        self._shadow_task: asyncio.Task | None = None
        self._manual_entry_task: asyncio.Task | None = None
        self._active_tick_task: asyncio.Task | None = None
        self._shutting_down = False
        # A process-local lock is required in addition to the shared DB lease:
        # multiple tasks in this worker share owner_id, so the DB lease alone
        # cannot distinguish overlapping passes from the same process.
        self._pass_lock = asyncio.Lock()

    async def _renew_until_stopped(self, stop_event: asyncio.Event) -> bool:
        """Heartbeat the shared lease; return False if ownership was lost."""
        heartbeat_seconds = max(1, self.lease_seconds // 3)
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=heartbeat_seconds)
                return True
            except TimeoutError:
                renewed = await self.paper_ledger_repository.renew_worker_lease(
                    lease_name=LEASE_NAME,
                    owner_id=self.owner_id,
                    now_ms=int(time.time() * 1000),
                    lease_duration_ms=self.lease_seconds * 1000,
                )
                if not renewed:
                    LOGGER.error("Paper scheduler lost its shared database lease")
                    return False
        return True

    async def _run_shadow_tracking(self, *, now_ms: int) -> None:
        """Run observational markouts outside the position and entry scheduler path."""
        try:
            await self.paper_shadow_trade_tracker.process_pending(now_ms=now_ms)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Shadow bookkeeping must never interrupt position or entry scheduling.
            LOGGER.warning(
                "Paper shadow outcome update failed (%s)",
                type(exc).__name__,
            )

    def _start_shadow_tracking(self, *, now_ms: int) -> None:
        """Start one non-blocking shadow pass; never overlap a previous pass."""
        if self.paper_shadow_trade_tracker is None:
            return
        if self._shadow_task is not None and not self._shadow_task.done():
            return
        self._shadow_task = asyncio.create_task(
            self._run_shadow_tracking(now_ms=now_ms),
            name="paper-shadow-outcome-tracker",
        )

    async def _run_scheduled_work(self, *, now_ms: int, force_auto_entry: bool = False):
        """Manage exits each tick and run autonomous selection when due or manually requested."""
        result = await self.paper_position_manager.manage_positions(now_ms=now_ms)
        self.last_result = result
        self._start_shadow_tracking(now_ms=now_ms)
        if self.paper_auto_entry_service is None:
            return result
        due = await self.paper_ledger_repository.claim_scheduler_job(
            job_name="autonomous-paper-entry",
            now_ms=now_ms,
            interval_ms=(120_000 if force_auto_entry else self.auto_entry_interval_seconds * 1000),
            # The shared worker lease prevents concurrent active scheduler passes.
            # Recover a crashed entry cycle well before its normal one-hour cadence.
            stale_timeout_ms=AUTO_ENTRY_STALE_TIMEOUT_MS,
            # A forced run already owns the exclusive shared worker lease, so a
            # running row with no live worker is an orphan and can be reclaimed.
            allow_running_recovery=force_auto_entry,
        )
        if not due:
            if force_auto_entry:
                raise RuntimeError(
                    "Manual paper-entry cycle could not claim its scheduler job."
                )
            return result
        try:
            self.last_auto_entry_result = await self.paper_auto_entry_service.run_cycle(
                now_ms=now_ms
            )
            self.last_auto_entry_error = None
            await self.paper_ledger_repository.complete_scheduler_job(
                job_name="autonomous-paper-entry",
                now_ms=int(time.time() * 1000),
                success=True,
                state=self.last_auto_entry_result.state,
            )
        except asyncio.CancelledError:
            self.last_auto_entry_error = "scheduler_shutdown_during_auto_entry"
            try:
                await self.paper_ledger_repository.complete_scheduler_job(
                    job_name="autonomous-paper-entry",
                    now_ms=int(time.time() * 1000),
                    success=False,
                    state="interrupted",
                    error=self.last_auto_entry_error,
                )
            except Exception as persist_exc:
                LOGGER.warning(
                    "Could not persist interrupted paper-entry job state (%s)",
                    type(persist_exc).__name__,
                )
            raise
        except Exception as exc:
            self.last_auto_entry_error = f"{type(exc).__name__}: {exc}"[:240]
            await self.paper_ledger_repository.complete_scheduler_job(
                job_name="autonomous-paper-entry",
                now_ms=int(time.time() * 1000),
                success=False,
                state="error",
                error=self.last_auto_entry_error,
            )
            raise
        return result

    async def _run_once_with_lease(
        self, *, now_ms: int | None = None, force_auto_entry: bool = False
    ) -> bool:
        """Run one management pass if this worker acquires the shared lease."""
        if not self.enabled:
            return False
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        acquired = await self.paper_ledger_repository.claim_worker_lease(
            lease_name=LEASE_NAME,
            owner_id=self.owner_id,
            now_ms=now,
            lease_duration_ms=self.lease_seconds * 1000,
        )
        if not acquired:
            self.runs_skipped_lease += 1
            return False

        self._lease_held = True
        self._pass_active = True
        self.last_started_at_ms = now
        heartbeat_stop = asyncio.Event()
        manager_task = asyncio.create_task(
            self._run_scheduled_work(now_ms=now, force_auto_entry=force_auto_entry),
            name="paper-position-manager-and-auto-entry-pass",
        )
        heartbeat_task = asyncio.create_task(
            self._renew_until_stopped(heartbeat_stop),
            name="paper-position-manager-lease-heartbeat",
        )
        try:
            done, _ = await asyncio.wait(
                {manager_task, heartbeat_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if heartbeat_task in done:
                lease_ok = await heartbeat_task
                if not lease_ok:
                    manager_task.cancel()
                    await asyncio.gather(manager_task, return_exceptions=True)
                    raise RuntimeError("Paper scheduler lost its database lease during a management pass.")
            self.last_result = await manager_task
            self.last_success_at_ms = now
            self.last_error = None
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:240]
            LOGGER.exception("Paper position management pass failed")
            raise
        finally:
            heartbeat_stop.set()
            if not heartbeat_task.done():
                await asyncio.gather(heartbeat_task, return_exceptions=True)
            if not manager_task.done():
                manager_task.cancel()
                await asyncio.gather(manager_task, return_exceptions=True)
            completed = int(time.time() * 1000)
            self.last_completed_at_ms = completed
            self.runs_completed += 1
            self._pass_active = False
            self._lease_held = False
            released = await self.paper_ledger_repository.release_worker_lease(
                lease_name=LEASE_NAME,
                owner_id=self.owner_id,
                now_ms=completed,
            )
            if not released:
                LOGGER.warning("Paper scheduler lease was no longer owned at release time")

    async def run_once(
        self, *, now_ms: int | None = None, force_auto_entry: bool = False
    ) -> bool:
        """Serialize this process's passes before acquiring the shared lease.

        The database lease coordinates different workers. This local lock also
        coordinates tasks that share this scheduler's owner_id, preventing one
        task from releasing a lease while another task is still using it.
        """
        if self._shutting_down:
            return False
        async with self._pass_lock:
            # A loop/manual task may have been waiting behind a manual run when
            # shutdown began. Re-check after acquiring the lock so it cannot
            # start fresh work during process teardown.
            if self._shutting_down:
                return False
            return await self._run_once_with_lease(
                now_ms=now_ms,
                force_auto_entry=force_auto_entry,
            )

    async def shutdown(self) -> None:
        """Stop accepting work and drain/cancel the detached manual paper-entry task."""
        self._shutting_down = True
        manual_task = self._manual_entry_task
        if manual_task is not None:
            if not manual_task.done():
                manual_task.cancel()
            await asyncio.gather(manual_task, return_exceptions=True)
            if self._manual_entry_task is manual_task:
                self._manual_entry_task = None

        active_tick = self._active_tick_task
        if active_tick is not None and not active_tick.done():
            active_tick.cancel()
            await asyncio.gather(active_tick, return_exceptions=True)
            if self._active_tick_task is active_tick:
                self._active_tick_task = None

        if self._shadow_task is not None and not self._shadow_task.done():
            self._shadow_task.cancel()
            await asyncio.gather(self._shadow_task, return_exceptions=True)

    async def run_auto_entry_now(self) -> dict:
        """Start an immediate paper cycle in the background and return without waiting for AI."""
        if self._shutting_down:
            raise RuntimeError("Paper scheduler is shutting down; manual entry is unavailable.")
        if not self.enabled or self.paper_auto_entry_service is None:
            raise RuntimeError("Autonomous paper entry is not enabled.")
        if self._manual_entry_task is not None and not self._manual_entry_task.done():
            raise RuntimeError("Another scheduler pass is already running; try again shortly.")
        now_ms = int(time.time() * 1000)
        job = await self.paper_ledger_repository.get_scheduler_job_status(
            job_name="autonomous-paper-entry",
        )
        # Shutdown can begin while the database status read is in flight.
        # Re-check before creating the detached task to close that race.
        if self._shutting_down:
            raise RuntimeError("Paper scheduler is shutting down; manual entry is unavailable.")
        last_started = int(job.get("last_started_at_ms") or 0) if job else 0
        if (
            last_started
            and now_ms >= last_started
            and now_ms - last_started < 120_000
            and job.get("last_state") != "interrupted"
        ):
            raise RuntimeError("Manual run cooldown active; try again in two minutes.")
        self._manual_entry_task = asyncio.create_task(
            self.run_once(force_auto_entry=True),
            name="paper-manual-auto-entry-cycle",
        )
        await asyncio.sleep(0)
        if self._manual_entry_task.done():
            error = self._manual_entry_task.exception()
            if error is not None:
                self._manual_entry_task = None
                raise RuntimeError(str(error)) from error
            if not self._manual_entry_task.result():
                self._manual_entry_task = None
                raise RuntimeError("Another scheduler pass is already running; try again shortly.")
        return {
            "started": True,
            "state": "running",
            "result": None,
            "scheduler": await self.status(),
        }

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        """Run immediately, then at a fixed interval; finish the active tick on shutdown."""
        if not self.enabled:
            return
        self._running = True
        LOGGER.info(
            "Paper position scheduler started (interval=%ss lease=%ss owner=%s)",
            self.interval_seconds,
            self.lease_seconds,
            self.owner_id,
        )
        try:
            while not stop_event.is_set():
                tick_task = asyncio.create_task(
                    self.run_once(),
                    name="paper-position-scheduler-active-tick",
                )
                self._active_tick_task = tick_task
                try:
                    await tick_task
                except asyncio.CancelledError:
                    # shutdown() cancels the child tick after the lifespan stop event
                    # is set. _run_scheduled_work persists an interrupted entry and
                    # _run_once_with_lease releases the shared lease before we exit.
                    if not stop_event.is_set() and not self._shutting_down:
                        raise
                    break
                except Exception:
                    # A transient API/database failure must not terminate future checks.
                    pass
                finally:
                    if self._active_tick_task is tick_task:
                        self._active_tick_task = None
                if stop_event.is_set():
                    break
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=self.interval_seconds)
                except TimeoutError:
                    continue
        finally:
            if self._shadow_task is not None and not self._shadow_task.done():
                self._shadow_task.cancel()
                await asyncio.gather(self._shadow_task, return_exceptions=True)
            if self._lease_held:
                self._lease_held = False
                await self.paper_ledger_repository.release_worker_lease(
                    lease_name=LEASE_NAME,
                    owner_id=self.owner_id,
                    now_ms=int(time.time() * 1000),
                )
            self._running = False
            LOGGER.info("Paper position scheduler stopped")

    async def status(self) -> PaperSchedulerStatus:
        status_snapshot = await self.paper_ledger_repository.get_scheduler_status_snapshot(
            lease_name=LEASE_NAME,
            job_name="autonomous-paper-entry",
        )
        lease = status_snapshot["lease"]
        auto_job = status_snapshot["job"]
        return PaperSchedulerStatus(
            enabled=self.enabled,
            running=self._running or self._pass_active,
            interval_seconds=self.interval_seconds,
            lease_seconds=self.lease_seconds,
            auto_entry_enabled=self.paper_auto_entry_service is not None,
            auto_entry_interval_seconds=(
                self.auto_entry_interval_seconds if self.paper_auto_entry_service is not None else None
            ),
            last_auto_entry_started_at_ms=(
                auto_job.get("last_started_at_ms") if auto_job else None
            ),
            last_auto_entry_completed_at_ms=(
                auto_job.get("last_completed_at_ms") if auto_job else None
            ),
            last_auto_entry_success_at_ms=(
                auto_job.get("last_success_at_ms") if auto_job else None
            ),
            last_auto_entry_state=auto_job.get("last_state") if auto_job else None,
            last_auto_entry_error=(
                auto_job.get("last_error") if auto_job else self.last_auto_entry_error
            ),
            last_auto_entry_model=(
                self.last_auto_entry_result.gemini_assessments[0].get("model_used")
                if self.last_auto_entry_result
                and self.last_auto_entry_result.gemini_assessments
                and isinstance(self.last_auto_entry_result.gemini_assessments[0], dict)
                else None
            ),
            last_started_at_ms=self.last_started_at_ms,
            last_completed_at_ms=self.last_completed_at_ms,
            last_success_at_ms=self.last_success_at_ms,
            runs_completed=self.runs_completed,
            runs_skipped_lease=self.runs_skipped_lease,
            last_error=self.last_error,
            last_result=self.last_result,
            shared_lease_owner=lease.get("owner_id") if lease else None,
            shared_lease_until_ms=lease.get("lease_until_ms") if lease else None,
        )
