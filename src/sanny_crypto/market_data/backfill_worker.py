"""Bounded, persistent historical candle backfill for the long-lived app worker."""

import asyncio
import logging
import time
from datetime import datetime, timezone

from sanny_crypto.paper.runner import (
    BACKFILL_LOOKBACK_DAYS,
    build_backfill_tasks,
    parse_backfill_task_job_name,
    run_resumable_backfill_tasks,
)
from sanny_crypto.selection.coverage import SelectionDataReadiness, requires_historical_backfill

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
        readiness_concurrency: int = 4,
    ) -> None:
        if interval_seconds < 60:
            raise ValueError("Historical backfill interval must be at least 60 seconds.")
        if initial_delay_seconds < 0:
            raise ValueError("Historical backfill initial delay cannot be negative.")
        if not 1 <= max_tasks_per_cycle <= 18:
            raise ValueError("Historical backfill task budget must be between one and 18.")
        if not 1 <= candidate_limit <= 200 or readiness_concurrency < 1:
            raise ValueError("Historical backfill candidate limits are invalid.")
        self.application = application
        self.interval_seconds = interval_seconds
        self.initial_delay_seconds = initial_delay_seconds
        self.max_tasks_per_cycle = max_tasks_per_cycle
        self.candidate_limit = candidate_limit
        self.readiness_concurrency = readiness_concurrency
        self._cycle_lock = asyncio.Lock()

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
        history_candidates = [
            candidate for candidate in scan.candidates
            if candidate.enabled
            and candidate.exchange_status == "NORMAL"
            and not any(reason in {
                "pair_disabled",
                "orders_suspended",
                "buy_orders_suspended",
                "sell_orders_suspended",
            } for reason in candidate.rejection_reasons)
        ]
        semaphore = asyncio.Semaphore(self.readiness_concurrency)
        cycle_started = time.monotonic()
        checked_candidates = 0
        pairs_needing_history = 0
        LOGGER.info(
            "Historical backfill readiness scan started: universe=%d "
            "scanner_eligible=%d history_candidates=%d concurrency=%d",
            scan.universe_count,
            len(eligible),
            len(history_candidates),
            self.readiness_concurrency,
        )

        async def needs_backfill(candidate) -> str | None:
            nonlocal checked_candidates, pairs_needing_history
            async with semaphore:
                frames = await application.state.backtest_service.load_frames(
                    candidate.pair,
                    limit=settings.paper_auto_entry_candle_limit,
                    now_ms=checked_at_ms,
                )
                readiness = SelectionDataReadiness().evaluate(
                    candidate.pair, frames, now_ms=checked_at_ms
                )
                needs_history = requires_historical_backfill(readiness)
                checked_candidates += 1
                if needs_history:
                    pairs_needing_history += 1
                if checked_candidates % 5 == 0 or checked_candidates == len(history_candidates):
                    LOGGER.info(
                        "Historical backfill readiness progress: checked=%d/%d "
                        "pairs_needing_history=%d elapsed_seconds=%.1f",
                        checked_candidates,
                        len(history_candidates),
                        pairs_needing_history,
                        time.monotonic() - cycle_started,
                    )
                return candidate.pair.lower() if needs_history else None

        inspected = await asyncio.gather(
            *(needs_backfill(candidate) for candidate in history_candidates)
        )
        backfill_pairs = [pair for pair in inspected if pair is not None]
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
        LOGGER.info(
            "Historical backfill cycle: scanner_eligible=%d history_universe=%d "
            "pairs_needing_history=%d unfinished_recovered=%d tasks_attempted=%d "
            "completed=%d partial=%d failed=%d deferred=%d skipped_completed=%d "
            "budget_exhausted=%s",
            len(eligible),
            len(history_candidates),
            len(backfill_pairs),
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
