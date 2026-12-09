"""Read-only endpoints for stored, normalized market-data events."""

import asyncio
import hashlib
import hmac
import json
import logging
import time

import httpx
from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import BitbankAPIError
from sanny_crypto.market_data.processor import MarketDataProcessor
from sanny_crypto.selection.coverage import SelectionDataReadiness
from sanny_crypto.selection.models import (
    MarketWideReadinessCandidate,
    MarketWideReadinessResponse,
)


router = APIRouter(prefix="/market-data", tags=["normalized-market-data"])

GITHUB_BACKFILL_REPOSITORY = "sannypro/sanny-crypto-ai-trader"
GITHUB_BACKFILL_WORKFLOW_PATH = ".github/workflows/market-data-backfill.yml"
LOGGER = logging.getLogger("uvicorn.error")


async def _run_backfill_cycle_background(app_state, worker, run_id: str, cycle_id: str, trigger_source: str, started_at_ms: int) -> None:
    """Run the bounded history batch after the signed workflow run has been acknowledged."""
    try:
        summary = await worker.run_cycle()
    except asyncio.CancelledError:
        app_state.market_data_backfill_cycle_status = {
            "status": "interrupted",
            "run_id": run_id,
            "cycle_id": cycle_id,
            "trigger_source": trigger_source,
            "started_at_ms": started_at_ms,
            "finished_at_ms": int(time.time() * 1000),
        }
        LOGGER.warning("Scheduled historical backfill cycle interrupted during shutdown")
        raise
    except Exception as exc:
        app_state.market_data_backfill_cycle_status = {
            "status": "failed",
            "run_id": run_id,
            "cycle_id": cycle_id,
            "trigger_source": trigger_source,
            "started_at_ms": started_at_ms,
            "finished_at_ms": int(time.time() * 1000),
            "error_type": type(exc).__name__,
        }
        LOGGER.exception(
            "Scheduled historical backfill cycle failed (%s)", type(exc).__name__
        )
    else:
        state = "completed_with_failures" if summary.get("tasks_failed", 0) else "completed"
        app_state.market_data_backfill_cycle_status = {
            "status": state,
            "run_id": run_id,
            "cycle_id": cycle_id,
            "trigger_source": trigger_source,
            "started_at_ms": started_at_ms,
            "finished_at_ms": int(time.time() * 1000),
            "summary": summary,
        }
        LOGGER.info(
            "Scheduled historical backfill cycle finished: state=%s "
            "tasks_attempted=%d tasks_completed=%d tasks_failed=%d "
            "tasks_deferred=%d pending=%d never_attempted=%d "
            "retry_eligible=%d retry_not_yet_claimable=%d "
            "oldest_historical_age_ms=%d oldest_task=%s unvisited=%d "
            "task_sample=%s",
            state,
            int(summary.get("tasks_attempted", 0) or 0),
            int(summary.get("tasks_completed", 0) or 0),
            int(summary.get("tasks_failed", 0) or 0),
            int(summary.get("tasks_deferred", 0) or 0),
            int(summary.get("pending_tasks_before_cycle", 0) or 0),
            int(summary.get("never_attempted_tasks", 0) or 0),
            int(summary.get("retry_eligible_tasks", 0) or 0),
            int(summary.get("retry_not_yet_claimable_tasks", 0) or 0),
            int(summary.get("oldest_pending_task_historical_age_ms", 0) or 0),
            str(summary.get("oldest_pending_task_key") or "-"),
            int(summary.get("unvisited_tasks", 0) or 0),
            json.dumps(summary.get("pending_task_key_sample", [])[:5]),
        )



def verify_supabase_cron_backfill_request(
    timestamp_text: str,
    signature: str,
    body: bytes,
    secret: str,
    *,
    now_seconds: int | None = None,
) -> bool:
    """Verify the narrowly scoped HMAC request emitted by Supabase pg_cron."""
    if not timestamp_text.isascii() or not timestamp_text.isdecimal() or len(timestamp_text) > 12:
        return False
    if not signature or len(signature) != 64:
        return False
    if not secret or len(body) == 0 or len(body) > 128:
        return False
    try:
        timestamp_seconds = int(timestamp_text)
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return False
    current_seconds = int(time.time()) if now_seconds is None else int(now_seconds)
    if abs(current_seconds - timestamp_seconds) > 300:
        return False
    # The scheduler is deliberately restricted to one constant payload. JSONB's
    # textual representation uses spaces after separators; mirror it for the HMAC.
    if payload != {"source": "supabase-cron"}:
        return False
    payload_text = json.dumps(payload, separators=(", ", ": "), ensure_ascii=False)
    signed_message = f"{timestamp_text}.{payload_text}".encode("utf-8")
    expected = hmac.new(secret.encode("utf-8"), signed_message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.lower())

async def verify_github_actions_backfill_run(run_id: str, token: str) -> bool:
    """Verify the short-lived repository-scoped GitHub Actions token and run."""
    if not run_id.isascii() or not run_id.isdecimal() or len(run_id) > 20:
        return False
    if not token or len(token) < 20:
        return False

    url = (
        "https://api.github.com/repos/"
        f"{GITHUB_BACKFILL_REPOSITORY}/actions/runs/{run_id}"
    )
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            run = response.json()
    except (httpx.HTTPError, ValueError):
        return False

    repository = run.get("repository") or {}
    return (
        run.get("id") == int(run_id)
        and repository.get("full_name") == GITHUB_BACKFILL_REPOSITORY
        # GitHub returns workflow paths with a ref suffix, e.g.
        # ".github/workflows/market-data-backfill.yml@refs/heads/main".
        # Compare the repository path only; branch is checked independently below.
        and str(run.get("path") or "").split("@", 1)[0] == GITHUB_BACKFILL_WORKFLOW_PATH
        and run.get("event") in {"schedule", "workflow_dispatch", "push"}
        and run.get("status") == "in_progress"
        and run.get("head_branch") == "main"
    )


def get_processor(request: Request) -> MarketDataProcessor:
    return request.app.state.market_data_processor


@router.get("/events")
async def list_normalized_events(
    request: Request,
    limit: int = Query(default=100, ge=1, le=1000),
    pair: str | None = Query(default=None, min_length=3, max_length=40),
    event_type: str | None = Query(
        default=None,
        pattern="^(ticker|trade|order_book|candle)$",
    ),
):
    processor = get_processor(request)
    try:
        events = await processor.list_events(limit=limit, pair=pair, event_type=event_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return events


@router.get("/status")
async def market_data_status(request: Request):
    processor: MarketDataProcessor = request.app.state.market_data_processor
    stream_worker = getattr(request.app.state, "bitbank_stream_worker", None)
    backtest_service = getattr(request.app.state, "backtest_service", None)
    history_cache = (
        backtest_service.cache_metrics()
        if backtest_service is not None and hasattr(backtest_service, "cache_metrics")
        else None
    )
    settings = request.app.state.settings
    return {
        "status": "ok",
        "exchange": "bitbank",
        "storage": "connected",
        "stream_enabled": settings.market_data_stream_enabled,
        "stream_connected": bool(stream_worker and stream_worker.connected),
        "stream_reconnect_count": stream_worker.reconnect_count if stream_worker else 0,
        "quality_metrics": processor.quality_status(),
        "history_cache": history_cache,
    }


@router.post("/backfill/cycle")
async def run_historical_backfill_cycle(
    request: Request,
    x_github_run_id: str | None = Header(default=None, alias="X-GitHub-Run-ID"),
    x_github_token: str | None = Header(default=None, alias="X-GitHub-Token"),
    x_backfill_timestamp: str | None = Header(default=None, alias="X-Backfill-Timestamp"),
    x_backfill_signature: str | None = Header(default=None, alias="X-Backfill-Signature"),
):
    """Run one bounded batch from an approved GitHub workflow or signed Supabase Cron."""
    settings = request.app.state.settings
    body = await request.body()
    secret = (
        settings.backfill_admin_token.get_secret_value()
        if settings.backfill_admin_token
        else ""
    )
    supabase_cron_authenticated = bool(
        x_backfill_timestamp
        and x_backfill_signature
        and verify_supabase_cron_backfill_request(
            x_backfill_timestamp, x_backfill_signature, body, secret
        )
    )

    github_run_authenticated = False
    if settings.backfill_github_actions_mode and x_github_run_id and x_github_token:
        github_run_authenticated = await verify_github_actions_backfill_run(
            x_github_run_id, x_github_token
        )

    if not settings.backfill_github_actions_mode and not secret:
        raise HTTPException(
            status_code=503,
            detail="No approved historical backfill trigger is configured.",
        )
    if not supabase_cron_authenticated and not github_run_authenticated:
        raise HTTPException(
            status_code=403,
            detail="Missing or invalid historical backfill authentication.",
        )

    trigger_source = "supabase-cron" if supabase_cron_authenticated else "github-actions"
    run_id = (
        x_github_run_id
        if github_run_authenticated and x_github_run_id
        else f"supabase-cron:{x_backfill_timestamp}"
    )
    worker = getattr(request.app.state, "market_data_backfill_worker", None)
    if worker is None:
        raise HTTPException(status_code=503, detail="Historical backfill worker is unavailable.")
    # A full readiness scan plus up to 12 historical tasks can outlive the
    # GitHub runner's request window. Acknowledge the verified webhook immediately
    # and run the bounded cycle as a tracked application task.
    active_task = getattr(request.app.state, "market_data_backfill_cycle_task", None)
    if active_task is not None and not active_task.done():
        current = getattr(request.app.state, "market_data_backfill_cycle_status", {})
        return JSONResponse(
            status_code=202,
            content={
                "status": "already_running",
                "run_id": current.get("run_id"),
                "cycle_id": current.get("cycle_id"),
            },
            headers={"Retry-After": "60"},
        )

    started_at_ms = int(time.time() * 1000)
    cycle_id = str(started_at_ms)
    request.app.state.market_data_backfill_cycle_status = {
        "status": "running",
        "run_id": run_id,
        "cycle_id": cycle_id,
        "trigger_source": trigger_source,
        "started_at_ms": started_at_ms,
    }
    task = asyncio.create_task(
        _run_backfill_cycle_background(
            request.app.state, worker, run_id, cycle_id, trigger_source, started_at_ms
        ),
        name="verified-github-actions-backfill-cycle",
    )
    request.app.state.market_data_backfill_cycle_task = task
    LOGGER.info(
        "Historical backfill cycle accepted: trigger_source=%s cycle_id=%s max_tasks=%d",
        trigger_source,
        cycle_id,
        int(getattr(worker, "max_tasks_per_cycle", 12)),
    )
    return JSONResponse(
        status_code=202,
        content={
            "status": "accepted",
            "run_id": run_id,
            "cycle_id": cycle_id,
            "trigger_source": trigger_source,
            "max_tasks_per_cycle": getattr(worker, "max_tasks_per_cycle", 12),
        },
        headers={"Retry-After": "60"},
    )


@router.get("/backfill/cycle/status")
async def historical_backfill_cycle_status(request: Request) -> dict:
    """Expose safe progress metadata for the latest bounded historical backfill cycle."""
    current = getattr(
        request.app.state, "market_data_backfill_cycle_status", {"status": "idle"}
    )
    task = getattr(request.app.state, "market_data_backfill_cycle_task", None)
    summary = current.get("summary") if isinstance(current, dict) else None
    summary_fields = (
        "tasks_attempted",
        "tasks_completed",
        "tasks_partial",
        "tasks_failed",
        "tasks_empty",
        "tasks_deferred",
        "tasks_skipped_completed",
        "budget_exhausted",
        "unvisited_tasks",
        "pending_tasks_before_cycle",
        "never_attempted_tasks",
        "retry_eligible_tasks",
        "retry_not_yet_claimable_tasks",
        "oldest_pending_task_historical_age_ms",
        "oldest_pending_task_key",
        "pending_task_key_sample",
    )
    safe_summary = (
        {key: summary[key] for key in summary_fields if key in summary}
        if isinstance(summary, dict)
        else None
    )
    return {
        "status": current.get("status", "idle"),
        "is_running": bool(task is not None and not task.done()),
        "trigger_source": current.get("trigger_source"),
        "run_id": current.get("run_id"),
        "cycle_id": current.get("cycle_id"),
        "started_at_ms": current.get("started_at_ms"),
        "finished_at_ms": current.get("finished_at_ms"),
        "error_type": current.get("error_type"),
        "summary": safe_summary,
    }


@router.get("/readiness/market-wide", response_model=MarketWideReadinessResponse)
async def market_wide_data_readiness(
    request: Request,
    limit: int = Query(default=200, ge=1, le=200),
) -> MarketWideReadinessResponse:
    """Explain scanner and historical-data blockers for every visible JPY pair."""
    catalog = request.app.state.bitbank_catalog_client
    market_client = request.app.state.bitbank_public_client
    scanner = request.app.state.market_scanner_engine
    settings = request.app.state.settings
    try:
        pairs, statuses, tickers = await asyncio.gather(
            catalog.get_pairs(),
            catalog.get_statuses(),
            market_client.get_tickers(quote_currency=settings.quote_currency),
        )
    except (BitbankCatalogError, BitbankAPIError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Could not refresh the Bitbank market universe for readiness diagnostics.",
        ) from exc

    generated_at_ms = int(time.time() * 1000)
    scan = scanner.scan(
        pairs,
        statuses,
        tickers,
        quote_currency=settings.quote_currency,
        limit=limit,
        now_ms=generated_at_ms,
    )
    backtest_service = request.app.state.backtest_service
    readiness_engine = SelectionDataReadiness()
    semaphore = asyncio.Semaphore(settings.market_data_api_readiness_concurrency)

    async def inspect_candidate(candidate):
        async with semaphore:
            try:
                summary_loader = getattr(backtest_service, "get_readiness_summary", None)
                summary = (
                    await summary_loader(
                        candidate.pair,
                        now_ms=generated_at_ms,
                        required_counts={"1min": 9600, "5min": 1920, "15min": 640},
                    )
                    if callable(summary_loader) else None
                )
                if summary is not None:
                    readiness = readiness_engine.evaluate_summary(
                        candidate.pair, summary, now_ms=generated_at_ms
                    )
                else:
                    frames = await backtest_service.load_frames(
                        candidate.pair,
                        limit=settings.paper_auto_entry_candle_limit,
                        now_ms=generated_at_ms,
                    )
                    readiness = readiness_engine.evaluate(
                        candidate.pair, frames, now_ms=generated_at_ms
                    )
                return MarketWideReadinessCandidate(
                    scanner_candidate=candidate,
                    data_readiness=readiness,
                )
            except Exception as exc:
                return MarketWideReadinessCandidate(
                    scanner_candidate=candidate,
                    readiness_error=type(exc).__name__,
                )

    inspected = await asyncio.gather(
        *(inspect_candidate(candidate) for candidate in scan.candidates)
    )
    ready_count = sum(
        item.data_readiness is not None
        and item.data_readiness.eligible_for_walk_forward
        for item in inspected
    )
    return MarketWideReadinessResponse(
        generated_at_ms=generated_at_ms,
        quote_currency=settings.quote_currency.upper(),
        universe_count=scan.universe_count,
        ticker_count=scan.ticker_count,
        scanner_eligible_count=scan.eligible_count,
        scanner_rejected_count=scan.rejected_count,
        data_ready_count=ready_count,
        candidates=inspected,
    )
