"""Bounded, persistent historical candle backfill for the long-lived app worker."""

import asyncio
import logging
import time
from datetime import datetime, timezone

from sqlalchemy.exc import SQLAlchemyError

from sanny_crypto.paper.runner import (
    BACKFILL_LOOKBACK_DAYS,
    build_backfill_tasks,
    parse_backfill_task_job_name,
    run_resumable_backfill_tasks,
)
from sanny_crypto.selection.coverage import (
    REQUIRED_COUNTS,
    SelectionDataReadiness,
    requires_historical_backfill,
)

LOGGER = logging.getLogger("uvicorn.error")


class HistoricalBackfillWorker:
    """Progress resumable Bitbank history without relying only on GitHub cron delivery."""

    def __init__(
        self,
        *,
        application,
        interval_seconds: int = 300,
        initial_delay_seconds: int = 60,
        max_tasks_per_cycle: int = 12,
        candidate_limit: int = 200,
        readiness_concurrency: int = 1,
        readiness_candidates_per_cycle: int = 4,
    ) -> None:
        if interval_seconds < 60:
            raise ValueError("Historical backfill interval must be at least 60 seconds.")
        if initial_delay_seconds < 0:
            raise ValueError("Historical backfill initial delay cannot be negative.")
        if not 1 <= max_tasks_per_cycle <= 18:
            raise ValueError("Historical backfill task budget must be between one and 18.")
        if (
            not 1 <= candidate_limit <= 200
            or readiness_concurrency < 1
            or not 1 <= readiness_candidates_per_cycle <= 200
        ):
            raise ValueError("Historical backfill candidate limits are invalid.")
        self.application = application
        self.interval_seconds = interval_seconds
        self.initial_delay_seconds = initial_delay_seconds
        self.max_tasks_per_cycle = max_tasks_per_cycle
        self.candidate_limit = candidate_limit
        self.readiness_concurrency = readiness_concurrency
        self.readiness_candidates_per_cycle = readiness_candidates_per_cycle
        self._cycle_lock = asyncio.Lock()

    @staticmethod
    def select_readiness_batch(candidates, *, cycle_index: int, batch_size: int):
        """Select a deterministic rotating window so large universes are not rescanned at once."""
        if batch_size < 1:
            raise ValueError("Readiness batch size must be at least one.")
        if not candidates:
            return []
        size = min(batch_size, len(candidates))
        start = (max(0, int(cycle_index)) * size) % len(candidates)
        return [
            candidates[(start + offset) % len(candidates)]
            for offset in range(size)
        ]

    async def run_cycle(self, *, now_ms: int | None = None) -> dict:
        """Run one cycle, skipping duplicate triggers within this process."""
        if self._cycle_lock.locked():
            LOGGER.info("Historical backfill cycle skipped: another cycle is already running")
            return {
                "state": "already_running",
                "tasks_attempted": 0,
                "tasks_completed": 0,
                "tasks_partial": 0,
                "tasks_failed": 0,
                "tasks_deferred": 0,
                "tasks_skipped_completed": 0,
                "readiness_scan_failures": 0,
                "budget_exhausted": False,
            }
        async with self._cycle_lock:
            return await self._run_cycle_unlocked(now_ms=now_ms)

    async def _run_cycle_unlocked(self, *, now_ms: int | None = None) -> dict:
        """Inspect active JPY pairs and process one bounded persistent task batch."""
        application = self.application
        settings = application.state.settings
        checked_at_ms = now_ms if now_ms is not None else int(time.time() * 1000)
        utc_today = datetime.fromtimestamp(
            checked_at_ms / 1000, timezone.utc
        ).date()

        pairs, statuses, tickers = await asyncio.gather(
            application.state.bitbank_catalog_client.get_pairs(),
            application.state.bitbank_catalog_client.get_statuses(),
            application.state.bitbank_public_client.get_tickers(
                quote_currency=settings.quote_currency
            ),
        )
        scan = application.state.market_scanner_engine.scan(
            pairs,
            statuses,
            tickers,
            quote_currency=settings.quote_currency,
            limit=self.candidate_limit,
            now_ms=checked_at_ms,
        )
        eligible = [
            candidate for candidate in scan.candidates
            if candidate.state == "eligible"
        ]
        # Historical research readiness is a separate concern from trade eligibility.
        # Backfill every enabled, normally trading pair with orders not suspended,
        # including low-turnover/wide-spread pairs. The scanner sorts eligible pairs
        # first, so the bounded task budget still prioritizes trade candidates.
        history_candidates = sorted(
            (
                candidate for candidate in scan.candidates
                if candidate.enabled
                and candidate.exchange_status == "NORMAL"
                and not any(reason in {
                    "pair_disabled",
                    "orders_suspended",
                    "buy_orders_suspended",
                    "sell_orders_suspended",
                } for reason in candidate.rejection_reasons)
            ),
            key=lambda candidate: candidate.pair.lower(),
        )
        eligible_rank = {
            candidate.pair.lower(): index
            for index, candidate in enumerate(eligible)
        }
        # The full 43-pair scan previously issued up to 129 sequential history
        # reads in one cycle and could monopolize the app's single Supavisor session.
        # Inspect a rotating four-pair window per five-minute cycle instead. The
        # deterministic time bucket and stable pair ordering keep rotation fair
        # across process restarts even when scanner ranks change between cycles.
        cycle_index = checked_at_ms // (self.interval_seconds * 1000)
        readiness_candidates = self.select_readiness_batch(
            history_candidates,
            cycle_index=cycle_index,
            batch_size=self.readiness_candidates_per_cycle,
        )
        semaphore = asyncio.Semaphore(self.readiness_concurrency)
        cycle_started = time.monotonic()
        checked_candidates = 0
        pairs_needing_history = 0
        LOGGER.info(
            "Historical backfill readiness scan started: universe=%d "
            "scanner_eligible=%d history_candidates=%d readiness_batch=%d "
            "cycle_index=%d concurrency=%d",
            scan.universe_count,
            len(eligible),
            len(history_candidates),
            len(readiness_candidates),
            cycle_index,
            self.readiness_concurrency,
        )

        async def needs_backfill(candidate) -> str | None:
            nonlocal checked_candidates, pairs_needing_history
            async with semaphore:
                backtest_service = application.state.backtest_service
                summary_loader = getattr(backtest_service, "get_readiness_summary", None)
                summary = (
                    await summary_loader(
                        candidate.pair,
                        now_ms=checked_at_ms,
                        required_counts=REQUIRED_COUNTS,
                    )
                    if callable(summary_loader) else None
                )
                if summary is not None:
                    readiness = SelectionDataReadiness().evaluate_summary(
                        candidate.pair, summary, now_ms=checked_at_ms
                    )
                    LOGGER.info(
                        "Backfill readiness summary loaded: pair=%s intervals=%d",
                        candidate.pair.lower(),
                        len(summary),
                    )
                else:
                    frames = await backtest_service.load_frames(
                        candidate.pair,
                        limit=settings.paper_auto_entry_candle_limit,
                        now_ms=checked_at_ms,
                        interval_limits=REQUIRED_COUNTS,
                        log_progress=True,
                        history_window_multiplier=2,
                    )
                    readiness = SelectionDataReadiness().evaluate(
                        candidate.pair, frames, now_ms=checked_at_ms
                    )
                needs_history = requires_historical_backfill(readiness)
                checked_candidates += 1
                if needs_history:
                    pairs_needing_history += 1
                if (
                    checked_candidates % 2 == 0
                    or checked_candidates == len(readiness_candidates)
                ):
                    LOGGER.info(
                        "Historical backfill readiness progress: checked=%d/%d "
                        "universe=%d pairs_needing_history=%d elapsed_seconds=%.1f",
                        checked_candidates,
                        len(readiness_candidates),
                        len(history_candidates),
                        pairs_needing_history,
                        time.monotonic() - cycle_started,
                    )
                return candidate.pair.lower() if needs_history else None

        inspection_results = await asyncio.gather(
            *(needs_backfill(candidate) for candidate in readiness_candidates),
            return_exceptions=True,
        )
        inspected = []
        readiness_scan_failures = 0
        for candidate, result in zip(readiness_candidates, inspection_results):
            if isinstance(result, asyncio.CancelledError):
                raise result
            if isinstance(result, SQLAlchemyError):
                readiness_scan_failures += 1
                LOGGER.warning(
                    "Historical backfill readiness query failed: pair=%s "
                    "error_type=%s; pair deferred to a later readiness cycle",
                    candidate.pair.lower(),
                    type(result).__name__,
                )
                continue
            if isinstance(result, BaseException):
                raise result
            inspected.append(result)
        # Preserve scanner priority among the pairs selected for this readiness
        # window while keeping the readiness rotation itself independent of rank.
        backfill_pairs = sorted(
            (pair for pair in inspected if pair is not None),
            key=lambda pair: (eligible_rank.get(pair, len(eligible_rank)), pair),
        )
        tasks = build_backfill_tasks(
            backfill_pairs,
            today=utc_today,
            lookback_days=BACKFILL_LOOKBACK_DAYS,
        )
        # Previously scheduled work must remain discoverable even when its pair is
        # no longer scanner-eligible or its task date falls outside the rolling window.
        unfinished = await application.state.paper_ledger_repository.list_unfinished_backfill_tasks()
        recovered_tasks = [
            task for row in unfinished
            if (task := parse_backfill_task_job_name(row.get("job_name", ""))) is not None
        ]
        tasks = list(dict.fromkeys([*tasks, *recovered_tasks]))
        summary = await run_resumable_backfill_tasks(
            application.state.paper_ledger_repository,
            application.state.bitbank_public_client,
            application.state.market_data_processor,
            tasks,
            now_ms=checked_at_ms,
            max_tasks=self.max_tasks_per_cycle,
        )
        summary["readiness_scan_failures"] = readiness_scan_failures
        LOGGER.info(
            "Historical backfill cycle: scanner_eligible=%d history_universe=%d "
            "pairs_needing_history=%d readiness_query_failures=%d "
            "unfinished_recovered=%d tasks_attempted=%d "
            "completed=%d partial=%d failed=%d deferred=%d skipped_completed=%d "
            "budget_exhausted=%s",
            len(eligible),
            len(history_candidates),
            len(backfill_pairs),
            readiness_scan_failures,
            len(recovered_tasks),
            summary["tasks_attempted"],
            summary["tasks_completed"],
            summary["tasks_partial"],
            summary["tasks_failed"],
            summary["tasks_deferred"],
            summary["tasks_skipped_completed"],
            summary["budget_exhausted"],
        )
        return summary

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        """Run bounded cycles sequentially; persistent task claims make restarts safe."""
        if self.initial_delay_seconds:
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=self.initial_delay_seconds
                )
                return
            except TimeoutError:
                pass

        while not stop_event.is_set():
            try:
                await self.run_cycle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                LOGGER.warning(
                    "Historical backfill cycle failed (%s)",
                    type(exc).__name__,
                )

            if stop_event.is_set():
                break
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=self.interval_seconds
                )
            except TimeoutError:
                continue
