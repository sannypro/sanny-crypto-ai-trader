"""One-shot GitHub Actions runner for the persistent paper-trading scheduler."""

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

from sqlalchemy.exc import SQLAlchemyError

from sqlalchemy.engine import make_url

from sanny_crypto.selection.coverage import (
    REQUIRED_COUNTS,
    SelectionDataReadiness,
    requires_historical_backfill,
)


LOGGER = logging.getLogger(__name__)

BACKFILL_TASK_RETRY_INTERVAL_MS = 15 * 60 * 1000
BACKFILL_TASK_STALE_TIMEOUT_MS = 5 * 60 * 1000
BACKFILL_LOOKBACK_DAYS = 9
BACKFILL_TASKS_PER_CYCLE = 18
BACKFILL_COVERAGE_PAIR_BATCH_SIZE = 3
BACKFILL_CHECKPOINT_PAIR_BATCH_SIZE = 3
BACKFILL_INTERVALS = ("1min", "5min", "15min")
MINIMUM_FRAME_COUNTS = dict(REQUIRED_COUNTS)


def backfill_timestamp_fingerprint(timestamps_ms) -> dict[str, int | str | list[int]]:
    """Return a deterministic SHA-256 fingerprint for unique UTC millisecond timestamps."""
    normalized = sorted({int(value) for value in timestamps_ms})
    canonical = ",".join(str(value) for value in normalized).encode("ascii")
    return {
        "fingerprint_version": 1,
        "expected_count": len(normalized),
        "timestamp_digest": hashlib.sha256(canonical).hexdigest(),
        "expected_timestamps_ms": normalized,
    }


def has_walk_forward_history(pair: str, frames: dict, *, now_ms: int) -> bool:
    """Use the selector's complete readiness gate, not candle counts alone."""
    return SelectionDataReadiness().evaluate(
        pair, frames, now_ms=now_ms
    ).eligible_for_walk_forward


def build_backfill_tasks(pairs: list[str], *, today, lookback_days: int = BACKFILL_LOOKBACK_DAYS):
    """Prioritize scanner-ranked pairs and interleave all timeframes within each day."""
    if lookback_days < 1:
        raise ValueError("lookback_days must be at least one.")
    normalized_pairs = list(dict.fromkeys(pair.lower() for pair in pairs))
    days = [
        today - timedelta(days=offset)
        for offset in range(lookback_days, 0, -1)
    ]
    # Complete multi-timeframe history for higher-ranked pairs progressively instead of
    # spending many cycles filling every pair's 1m history before any 5m/15m history.
    # Never-attempted tasks still outrank retries in run_resumable_backfill_tasks, so a
    # repeatedly failing early pair cannot starve later eligible pairs.
    return [
        (pair, day, interval)
        for pair in normalized_pairs
        for day in days
        for interval in BACKFILL_INTERVALS
    ]


def backfill_task_job_name(pair: str, task_date, interval: str) -> str:
    """Return a stable, bounded scheduler key for one pair/date/timeframe."""
    normalized_pair = pair.lower().replace("_", "-")
    job_name = f"candle-bf-{normalized_pair}-{task_date:%Y%m%d}-{interval}"
    if len(job_name) > 64:
        raise ValueError("Backfill task job name exceeds the scheduler key limit.")
    return job_name


def parse_backfill_task_job_name(job_name: str) -> tuple[str, date, str] | None:
    """Recover an exact previously scheduled pair/day/timeframe from its stable key."""
    match = re.fullmatch(
        r"candle-bf-([a-z0-9]+(?:-[a-z0-9]+)*)-(\d{8})-(1min|5min|15min)",
        str(job_name),
    )
    if match is None:
        return None
    pair_token, date_token, interval = match.groups()
    try:
        task_date = datetime.strptime(date_token, "%Y%m%d").date()
    except ValueError:
        return None
    return pair_token.replace("-", "_"), task_date, interval


async def run_resumable_backfill_tasks(
    repository,
    bitbank_client,
    market_data_processor,
    tasks: list[tuple[str, object, str]],
    *,
    now_ms: int,
    max_tasks: int = BACKFILL_TASKS_PER_CYCLE,
) -> dict:
    """Fetch bounded daily candles, persisting completion independently per task."""
    if max_tasks < 1:
        raise ValueError("max_tasks must be at least one.")

    aggregate = {
        "tasks_attempted": 0,
        "tasks_completed": 0,
        "tasks_partial": 0,
        "tasks_empty": 0,
        "tasks_failed": 0,
        "tasks_deferred": 0,
        "tasks_skipped_completed": 0,
        "task_budget": max_tasks,
        "budget_exhausted": False,
        "unvisited_tasks": 0,
        "pending_tasks_before_cycle": 0,
        "never_attempted_tasks": 0,
        "retry_eligible_tasks": 0,
        "retry_not_yet_claimable_tasks": 0,
        "oldest_pending_task_historical_age_ms": 0,
        "oldest_pending_task_key": None,
        "pending_task_key_sample": [],
        "per_pair": {},
    }

    def pair_stats(pair: str) -> dict:
        return aggregate["per_pair"].setdefault(pair, {
            "tasks_attempted": 0,
            "tasks_completed": 0,
            "tasks_partial": 0,
            "tasks_empty": 0,
            "tasks_failed": 0,
            "tasks_deferred": 0,
            "tasks_skipped_completed": 0,
        })

    # Prepare the full bounded task list before querying persisted candle coverage.
    task_specs = []
    for index, (raw_pair, task_date, interval) in enumerate(tasks):
        pair = raw_pair.lower()
        job_name = backfill_task_job_name(pair, task_date, interval)
        task_specs.append((index, pair, task_date, interval, job_name))

    data_repository = getattr(market_data_processor, "repository", None)
    exact_timestamp_reader = getattr(
        data_repository, "get_persisted_candle_timestamps", None
    )
    checkpoint_reader = getattr(repository, "get_backfill_checkpoints", None)
    checkpoint_writer = getattr(repository, "save_backfill_checkpoint", None)
    checkpoint_batch_reader = getattr(
        data_repository, "get_persisted_candle_timestamp_sets", None
    )
    existing_by_name = await repository.get_scheduler_job_statuses(
        job_names=[item[4] for item in task_specs]
    )
    completed_specs = [
        item for item in task_specs
        if (existing_by_name.get(item[4]) or {}).get("last_state") == "completed"
    ]
    checkpoint_by_name = {}
    if completed_specs and callable(checkpoint_reader):
        checkpoint_by_name = await checkpoint_reader(
            job_names=[item[4] for item in completed_specs]
        )

    verified_completed_names = set()
    checkpoint_records = []
    if callable(checkpoint_batch_reader):
        for _, pair, _, interval, job_name in completed_specs:
            checkpoint = checkpoint_by_name.get(job_name)
            expected_timestamps = (
                checkpoint.get("expected_timestamps_ms") if checkpoint else None
            )
            if (
                not checkpoint
                or int(checkpoint.get("fingerprint_version") or 0) != 1
                or not isinstance(expected_timestamps, list)
                or not expected_timestamps
            ):
                # Legacy completed rows are unverified; reconcile them from source.
                continue
            checkpoint_records.append({
                "pair": pair,
                "interval": interval,
                "job_name": job_name,
                "expected_timestamps_ms": expected_timestamps,
                "expected_count": int(checkpoint["expected_count"]),
                "timestamp_digest": str(checkpoint["timestamp_digest"]),
            })

    # Batch checkpoint membership by at most three pairs to cap the timestamp IN
    # list below 50,000 values and avoid one database round-trip per completed task.
    checkpoint_pairs = sorted({item["pair"] for item in checkpoint_records})
    for offset in range(0, len(checkpoint_pairs), BACKFILL_CHECKPOINT_PAIR_BATCH_SIZE):
        pair_batch = set(
            checkpoint_pairs[offset:offset + BACKFILL_CHECKPOINT_PAIR_BATCH_SIZE]
        )
        batch_records = [
            item for item in checkpoint_records if item["pair"] in pair_batch
        ]
        try:
            persisted_by_pair_interval = await checkpoint_batch_reader(
                checkpoints=[
                    {
                        "pair": item["pair"],
                        "interval": item["interval"],
                        "expected_timestamps_ms": item["expected_timestamps_ms"],
                    }
                    for item in batch_records
                ]
            )
        except SQLAlchemyError as exc:
            LOGGER.warning(
                "Backfill checkpoint batch verification failed; tasks will be revalidated: "
                "pair_count=%d error_type=%s",
                len(pair_batch), type(exc).__name__,
            )
            continue
        for item in batch_records:
            expected = set(int(value) for value in item["expected_timestamps_ms"])
            persisted = persisted_by_pair_interval.get(
                (item["pair"], item["interval"]), set()
            )
            actual = backfill_timestamp_fingerprint(expected.intersection(persisted))
            if (
                actual["expected_count"] == item["expected_count"]
                and actual["timestamp_digest"] == item["timestamp_digest"]
            ):
                verified_completed_names.add(item["job_name"])

    # Inspect all checkpoints in one database round-trip. A full universe can
    # create hundreds of pair/date/timeframe tasks; querying each key separately
    # adds avoidable latency before the bounded 18-task execution budget begins.
    # Prioritize never-attempted tasks before retries. Otherwise a repeatedly
    # failing early task can consume every cycle's bounded budget and starve
    # later pairs/dates/timeframes indefinitely.
    pending_tasks = []
    for index, pair, task_date, interval, job_name in task_specs:
        stats = pair_stats(pair)
        existing = existing_by_name.get(job_name)
        if job_name in verified_completed_names:
            aggregate["tasks_skipped_completed"] += 1
            stats["tasks_skipped_completed"] += 1
            continue

        last_started_at_ms = (
            int(existing.get("last_started_at_ms") or 0)
            if existing else 0
        )
        pending_tasks.append((
            last_started_at_ms > 0,
            last_started_at_ms,
            index,
            pair,
            task_date,
            interval,
            job_name,
        ))

    # New work first; then retry the oldest previously attempted tasks first.
    # The original task index is a stable tie-breaker for deterministic runs.
    pending_tasks.sort(key=lambda item: (item[0], item[1], item[2]))

    # Snapshot bounded fairness diagnostics before claims. These are observational
    # only: they do not reorder tasks, claim rows, or change the execution budget.
    aggregate["pending_tasks_before_cycle"] = len(pending_tasks)
    aggregate["never_attempted_tasks"] = sum(
        1 for item in pending_tasks if not item[0]
    )

    def retry_is_claimable(item) -> bool:
        last_started_at_ms = item[1]
        if not item[0] or now_ms < last_started_at_ms:
            return False
        existing = existing_by_name.get(item[6]) or {}
        state = existing.get("last_state")
        last_completed_at_ms = existing.get("last_completed_at_ms")
        running_unfinished = (
            state == "running"
            and (
                last_completed_at_ms is None
                or int(last_completed_at_ms) < last_started_at_ms
            )
        )
        age_ms = now_ms - last_started_at_ms
        return (
            state == "interrupted"
            or (running_unfinished and age_ms >= BACKFILL_TASK_STALE_TIMEOUT_MS)
            or age_ms >= BACKFILL_TASK_RETRY_INTERVAL_MS
        )

    aggregate["retry_eligible_tasks"] = sum(
        1 for item in pending_tasks if retry_is_claimable(item)
    )
    aggregate["retry_not_yet_claimable_tasks"] = (
        aggregate["pending_tasks_before_cycle"]
        - aggregate["never_attempted_tasks"]
        - aggregate["retry_eligible_tasks"]
    )
    if pending_tasks:
        oldest_task = min(
            pending_tasks,
            key=lambda item: (
                item[4],
                item[3],
                item[5],
                item[2],
            ),
        )
        oldest_task_start_ms = int(datetime.combine(
            oldest_task[4], datetime.min.time(), tzinfo=timezone.utc
        ).timestamp() * 1000)
        aggregate["oldest_pending_task_historical_age_ms"] = max(
            0, now_ms - oldest_task_start_ms
        )
        aggregate["oldest_pending_task_key"] = oldest_task[6]
    aggregate["pending_task_key_sample"] = [
        item[6] for item in pending_tasks[:5]
    ]

    for pending_index, (_, _, _, pair, task_date, interval, job_name) in enumerate(pending_tasks):
        stats = pair_stats(pair)
        if aggregate["tasks_attempted"] >= max_tasks:
            aggregate["budget_exhausted"] = True
            aggregate["unvisited_tasks"] = len(pending_tasks) - pending_index
            break

        claimed_at_ms = now_ms + aggregate["tasks_attempted"] * 1_000
        persisted_count = None
        claimed = await repository.claim_scheduler_job(
            job_name=job_name,
            now_ms=claimed_at_ms,
            interval_ms=BACKFILL_TASK_RETRY_INTERVAL_MS,
            stale_timeout_ms=BACKFILL_TASK_STALE_TIMEOUT_MS,
        )
        if not claimed:
            aggregate["tasks_deferred"] += 1
            stats["tasks_deferred"] += 1
            continue

        aggregate["tasks_attempted"] += 1
        stats["tasks_attempted"] += 1
        try:
            candles = await bitbank_client.get_candlesticks(
                pair, interval, date=task_date.strftime("%Y%m%d"),
            )
            if not candles:
                await repository.complete_scheduler_job(
                    job_name=job_name,
                    now_ms=claimed_at_ms + 1,
                    success=False,
                    state="empty",
                    error="Bitbank returned no candles for this date/timeframe.",
                )
                aggregate["tasks_empty"] += 1
                stats["tasks_empty"] += 1
                task_state = "empty"
                received = accepted = duplicates = rejected = 0
            else:
                received = len(candles)
                accepted = duplicates = rejected = 0

                # Validate the entire response before ingestion. A malformed response
                # must not write candles outside this task's pair/timeframe/UTC day.
                utc_day_start = datetime.combine(
                    task_date, datetime.min.time(), tzinfo=timezone.utc
                )
                start_ms = int(utc_day_start.timestamp() * 1000)
                end_ms = start_ms + 24 * 60 * 60 * 1000
                candle_timestamps = []
                date_scope_matches = True
                for candle in candles:
                    value = candle.get("timestamp") if isinstance(candle, dict) else getattr(candle, "timestamp", None)
                    candle_pair = candle.get("pair") if isinstance(candle, dict) else getattr(candle, "pair", None)
                    candle_interval = candle.get("interval") if isinstance(candle, dict) else getattr(candle, "interval", None)
                    try:
                        timestamp_ms = int(value)
                    except (TypeError, ValueError):
                        date_scope_matches = False
                        continue
                    candle_timestamps.append(timestamp_ms)
                    if (
                        str(candle_pair).lower() != pair
                        or candle_interval != interval
                        or not start_ms <= timestamp_ms < end_ms
                    ):
                        date_scope_matches = False

                unique_timestamps = set(candle_timestamps)
                if len(unique_timestamps) != len(candles):
                    date_scope_matches = False

                if date_scope_matches:
                    ingest = await market_data_processor.ingest_candles(
                        candles, source="rest_historical",
                    )
                    accepted = ingest.accepted
                    duplicates = ingest.duplicates
                    rejected = (
                        ingest.stale + ingest.out_of_order + ingest.future_timestamp
                    )
                    timestamp_reader = getattr(
                        data_repository, "get_persisted_candle_timestamps", None
                    )
                    if callable(timestamp_reader):
                        persisted_timestamps = await timestamp_reader(
                            pair=pair,
                            interval=interval,
                            timestamps_ms=sorted(unique_timestamps),
                        )
                        persisted_count = len(persisted_timestamps)
                        persistence_matches = unique_timestamps.issubset(
                            persisted_timestamps
                        )
                    else:
                        # A daily count cannot prove timestamp-set equality. Fail closed
                        # rather than marking an unverifiable task complete.
                        persisted_count = None
                        persistence_matches = False
                else:
                    # Reject the complete response instead of ingesting any out-of-scope
                    # or duplicate timestamps from a malformed exchange response.
                    rejected = received
                    persisted_count = None
                    persistence_matches = False

                if not date_scope_matches:
                    task_error = "Bitbank candle response did not match the requested UTC date/timeframe or contained duplicate timestamps."
                elif rejected:
                    task_error = f"{rejected} candle quality rejections"
                elif not persistence_matches:
                    task_error = (
                        "Persisted candle coverage shortfall (timestamp gap): "
                        f"{persisted_count} of {len(unique_timestamps)} requested timestamps found."
                    )
                else:
                    task_error = None

                task_state = "completed" if task_error is None else "partial"
                if (
                    task_state == "completed"
                    and callable(exact_timestamp_reader)
                    and callable(checkpoint_writer)
                ):
                    fingerprint = backfill_timestamp_fingerprint(unique_timestamps)
                    await checkpoint_writer(
                        job_name=job_name,
                        fingerprint_version=int(fingerprint["fingerprint_version"]),
                        expected_count=int(fingerprint["expected_count"]),
                        timestamp_digest=str(fingerprint["timestamp_digest"]),
                        expected_timestamps_ms=list(fingerprint["expected_timestamps_ms"]),
                        updated_at_ms=claimed_at_ms + 1,
                    )
                await repository.complete_scheduler_job(
                    job_name=job_name,
                    now_ms=claimed_at_ms + 1,
                    success=task_state == "completed",
                    state=task_state,
                    error=task_error,
                )
                aggregate[f"tasks_{task_state}"] += 1
                stats[f"tasks_{task_state}"] += 1
        except Exception as exc:
            await repository.complete_scheduler_job(
                job_name=job_name,
                now_ms=claimed_at_ms + 1,
                success=False,
                state="error",
                error=f"{type(exc).__name__}: {exc}"[:240],
            )
            aggregate["tasks_failed"] += 1
            stats["tasks_failed"] += 1
            task_state = "error"
            received = accepted = duplicates = rejected = 0

        print(json.dumps({
            "event": "historical_backfill_task_completed",
            "pair": pair,
            "date": task_date.strftime("%Y%m%d"),
            "interval": interval,
            "state": task_state,
            "received": received,
            "accepted": accepted,
            "duplicates": duplicates,
            "rejected": rejected,
            "persisted": persisted_count,
        }), flush=True)

    return aggregate


def database_target_diagnostics(database_url: str, expected_project_ref: str) -> dict:
    """Return safe connection metadata without ever exposing credentials."""
    try:
        url = make_url(database_url)
    except Exception as exc:
        return {"parse_state": "invalid", "error_type": type(exc).__name__}

    host = (url.host or "").lower()
    username = url.username or ""
    pooler = host.endswith(".pooler.supabase.com")
    expected_user = f"postgres.{expected_project_ref}" if pooler else "postgres"
    expected_host = None if pooler else host == f"db.{expected_project_ref}.supabase.co"
    userinfo = database_url.split("://", 1)[-1].split("@", 1)[0]
    raw_password = userinfo.split(":", 1)[1] if ":" in userinfo else ""
    decoded_password = url.password or ""
    canonical_encoded_password = quote(decoded_password, safe="-._~")
    return {
        "parse_state": "valid",
        "driver": url.drivername,
        "host": host,
        "port": url.port,
        "username": username,
        "database": url.database,
        "connection_type": "supabase_session_pooler" if pooler else "direct_or_other",
        "pooler_host_detected": pooler,
        "password_present": url.password is not None and url.password != "",
        "password_length": len(decoded_password),
        "password_contains_reserved_chars": any(
            char in ":/?#[]@!$&'()*+,;=% " for char in decoded_password
        ),
        "password_reserved_chars_percent_encoded": (
            raw_password.lower() == canonical_encoded_password.lower()
        ),
        "password_has_malformed_percent_escape": bool(
            re.search(r"%(?![0-9a-fA-F]{2})", raw_password)
        ),
        "username_matches_expected": username == expected_user,
        "host_matches_expected_project": expected_host,
        "expected_project_ref": expected_project_ref,
    }


def _validate_runtime(settings) -> None:
    database_url = settings.database_url.lower()
    if not database_url.startswith(("postgresql://", "postgres://", "postgresql+asyncpg://")):
        raise RuntimeError("DATABASE_URL must point to persistent Supabase PostgreSQL storage.")
    if settings.gemini_api_key is None or not settings.gemini_api_key.get_secret_value():
        raise RuntimeError("GEMINI_API_KEY is missing; Gemini-first analysis must fail closed.")
    if settings.trading_mode != "paper" or settings.live_trading_enabled:
        raise RuntimeError("The GitHub Actions runner is restricted to paper mode.")
    if settings.paper_position_scheduler_autostart:
        raise RuntimeError(
            "Set PAPER_POSITION_SCHEDULER_AUTOSTART=false for one-shot GitHub Actions execution."
        )


async def _refresh_market_data(application, *, now_ms: int) -> dict:
    settings = application.state.settings
    # Bitbank's candlestick date segment is UTC-keyed. Use UTC for both the
    # current-day refresh and the completed-day backfill plan; JST remains the
    # display/risk timezone elsewhere in the application.
    utc_now = datetime.fromtimestamp(now_ms / 1000, timezone.utc)
    today = utc_now.date()
    today_text = today.strftime("%Y%m%d")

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
        limit=200,
        now_ms=now_ms,
    )
    eligible = [
        item for item in scan.candidates if item.state == "eligible"
    ][: settings.paper_auto_entry_max_pairs]

    current_day_results = {}
    backfill_pairs = []
    for candidate in eligible:
        pair = candidate.pair.lower()
        print(json.dumps({
            "event": "market_data_candidate_started", "pair": pair,
        }), flush=True)
        interval_results = {}
        for interval in BACKFILL_INTERVALS:
            try:
                candles = await application.state.bitbank_public_client.get_candlesticks(
                    pair, interval, date=today_text
                )
                summary = await application.state.market_data_processor.ingest_candles(
                    candles, source="rest_historical"
                )
                interval_results[interval] = {
                    "received": len(candles),
                    "accepted": summary.accepted,
                    "duplicates": summary.duplicates,
                    "rejected": (
                        summary.stale + summary.out_of_order + summary.future_timestamp
                    ),
                }
            except Exception as exc:
                interval_results[interval] = {"error_type": type(exc).__name__}

        current_day_results[pair] = interval_results
        frames = await application.state.backtest_service.load_frames(
            pair,
            limit=settings.paper_auto_entry_candle_limit,
            interval_limits={"1min": settings.paper_auto_entry_candle_limit, "5min": 2000, "15min": 1000},
            now_ms=now_ms,
            history_window_multiplier=2,
        )
        readiness = SelectionDataReadiness().evaluate(
            pair, frames, now_ms=now_ms
        )
        if requires_historical_backfill(readiness):
            backfill_pairs.append(pair)

    tasks = build_backfill_tasks(backfill_pairs, today=today)
    backfill_summary = await run_resumable_backfill_tasks(
        application.state.paper_ledger_repository,
        application.state.bitbank_public_client,
        application.state.market_data_processor,
        tasks,
        now_ms=int(time.time() * 1000),
        max_tasks=BACKFILL_TASKS_PER_CYCLE,
    )

    results = []
    for candidate in eligible:
        pair = candidate.pair.lower()
        readiness_checked_at_ms = int(time.time() * 1000)
        frames = await application.state.backtest_service.load_frames(
            pair,
            limit=settings.paper_auto_entry_candle_limit,
            interval_limits={"1min": settings.paper_auto_entry_candle_limit, "5min": 2000, "15min": 1000},
            now_ms=readiness_checked_at_ms,
            history_window_multiplier=2,
        )
        history = {
            interval: len(frames.get(interval, []))
            for interval in BACKFILL_INTERVALS
        }
        walk_forward_ready = has_walk_forward_history(
            pair, frames, now_ms=readiness_checked_at_ms
        )
        pair_backfill = backfill_summary["per_pair"].get(pair)
        if pair_backfill is None:
            backfill_result = {
                "state": "not_required" if walk_forward_ready else "in_progress"
            }
        else:
            backfill_result = {
                "state": "ready" if walk_forward_ready else "in_progress",
                **pair_backfill,
            }
        results.append({
            "pair": pair,
            "current_day_candles": current_day_results[pair],
            "closed_history_counts": history,
            "walk_forward_history_ready": walk_forward_ready,
            "walk_forward_readiness_checked_at_ms": readiness_checked_at_ms,
            "historical_backfill": backfill_result,
        })

    return {
        "scanner_eligible_count": scan.eligible_count,
        "backfill_task_summary": {
            key: value for key, value in backfill_summary.items() if key != "per_pair"
        },
        "pairs_prepared": results,
    }

async def run_paper_cycle() -> int:
    # Emit safe URL metadata before application lifespan initializes the database.
    from sanny_crypto.config import get_settings
    from sanny_crypto.main import app

    settings = get_settings()
    expected_ref = os.getenv("EXPECTED_SUPABASE_PROJECT_REF", "")
    print(json.dumps({
        "event": "database_connection_target_diagnostic",
        "target": database_target_diagnostics(settings.database_url, expected_ref),
    }, ensure_ascii=False), flush=True)

    async with app.router.lifespan_context(app):
        settings = app.state.settings
        _validate_runtime(settings)

        now_ms = int(time.time() * 1000)
        news_summary = {"state": "error"}
        print(json.dumps({"event": "news_refresh_started"}), flush=True)
        try:
            news = await app.state.news_intelligence_service.refresh()
            news_summary = news.model_dump(mode="json")
        except Exception as exc:
            news_summary = {"state": "error", "error_type": type(exc).__name__}
        print(json.dumps({
            "event": "news_refresh_completed", "summary": news_summary,
        }, ensure_ascii=False), flush=True)

        print(json.dumps({"event": "market_data_refresh_started"}), flush=True)
        market_summary = await _refresh_market_data(app, now_ms=now_ms)
        print(json.dumps({
            "event": "market_data_refresh_completed", "summary": market_summary,
        }, ensure_ascii=False), flush=True)
        scheduler = app.state.paper_position_scheduler
        if not scheduler.enabled:
            raise RuntimeError("Paper scheduler is disabled by configuration.")

        print(json.dumps({"event": "paper_scheduler_run_started"}), flush=True)
        ran = await scheduler.run_once(now_ms=int(time.time() * 1000))
        status = await scheduler.status()
        report_generated_at_ms = int(time.time() * 1000)
        report_data = {}
        try:
            portfolio_snapshot = await app.state.paper_ledger_repository.get_portfolio_snapshot(limit=20)
            report_data["paper_portfolio"] = portfolio_snapshot.model_dump(mode="json")
            report_data["performance_ledger"] = (
                await app.state.paper_ledger_repository.get_performance_ledger_summary()
            )
        except Exception as exc:
            report_data["account_snapshot_error_type"] = type(exc).__name__

        try:
            report_data["decision_analytics"] = (
                await app.state.paper_ledger_repository.get_auto_entry_decision_analytics(
                    now_ms=report_generated_at_ms,
                    timezone_name=settings.default_timezone,
                    sample_limit=500,
                )
            )
        except Exception as exc:
            report_data["decision_analytics_error_type"] = type(exc).__name__

        try:
            report_data["latest_decision_audit"] = (
                await app.state.paper_ledger_repository.list_recent_auto_entry_decisions(limit=1)
            )
        except Exception as exc:
            report_data["latest_decision_audit_error_type"] = type(exc).__name__

        try:
            performance_report = await app.state.paper_performance_service.get_report(
                now_ms=report_generated_at_ms
            )
            report_data["performance_report"] = performance_report.model_dump(mode="json")
        except Exception as exc:
            # A missing/stale market mark must not block the paper cycle or imply zero unrealized P&L.
            report_data["performance_report_error_type"] = type(exc).__name__

        output = {
            "mode": "paper",
            "generated_at_ms": report_generated_at_ms,
            "analysis_order": "gemini_then_python",
            "scheduler_ran": ran,
            "scheduler_state": "completed" if ran else "skipped_database_lease",
            "auto_entry_interval_seconds": settings.paper_auto_entry_interval_seconds,
            "news_refresh": news_summary,
            "market_data_refresh": market_summary,
            "position_management": (
                scheduler.last_result.model_dump(mode="json")
                if hasattr(scheduler.last_result, "model_dump")
                else scheduler.last_result
            ),
            "auto_entry": (
                scheduler.last_auto_entry_result.model_dump(mode="json")
                if hasattr(scheduler.last_auto_entry_result, "model_dump")
                else scheduler.last_auto_entry_result
            ),
            "scheduler_status": status.model_dump(mode="json"),
            **report_data,
        }
        try:
            from sanny_crypto.paper.run_summary import (
                append_github_step_summary,
                render_paper_run_summary,
            )

            markdown_summary = render_paper_run_summary(
                output, timezone_name=settings.default_timezone
            )
            summary_written = append_github_step_summary(markdown_summary)
            print(json.dumps({
                "event": "paper_run_summary_written" if summary_written else "paper_run_summary_not_available",
            }), flush=True)
            if not summary_written:
                print(markdown_summary, flush=True)
        except Exception as exc:
            # Reporting is best-effort: it must never interrupt paper execution or shutdown.
            print(json.dumps({
                "event": "paper_run_summary_error",
                "error_type": type(exc).__name__,
            }), flush=True)
        print(json.dumps(output, ensure_ascii=False, default=str))
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(run_paper_cycle()))


if __name__ == "__main__":
    main()
