"""Read-only endpoints for stored, normalized market-data events."""

import asyncio
import hashlib
import hmac
import json
import logging
import time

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

BACKFILL_SIGNATURE_MAX_AGE_SECONDS = 300
BACKFILL_SIGNATURE_BODY = {"source": "supabase-cron"}
BACKFILL_SIGNATURE_MAX_BODY_BYTES = 128
LOGGER = logging.getLogger(__name__)


async def _run_backfill_cycle_background(app_state, worker, run_id: str, started_at_ms: int) -> None:
    """Run one bounded cycle after the signed webhook has been acknowledged."""
    try:
        summary = await worker.run_cycle()
    except asyncio.CancelledError:
        app_state.market_data_backfill_cycle_status = {
            "status": "interrupted",
            "run_id": run_id,
            "started_at_ms": started_at_ms,
            "finished_at_ms": int(time.time() * 1000),
        }
        LOGGER.warning("Scheduled historical backfill cycle interrupted during shutdown")
        raise
    except Exception as exc:
        app_state.market_data_backfill_cycle_status = {
            "status": "failed",
            "run_id": run_id,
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
            "started_at_ms": started_at_ms,
            "finished_at_ms": int(time.time() * 1000),
            "summary": summary,
        }
        LOGGER.info(
            "Scheduled historical backfill cycle finished: state=%s tasks_attempted=%d "
            "tasks_completed=%d tasks_failed=%d tasks_deferred=%d",
            state,
            summary.get("tasks_attempted", 0),
            summary.get("tasks_completed", 0),
            summary.get("tasks_failed", 0),
            summary.get("tasks_deferred", 0),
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
    settings = request.app.state.settings
    return {
        "status": "ok",
        "exchange": "bitbank",
        "storage": "connected",
        "stream_enabled": settings.market_data_stream_enabled,
        "stream_connected": bool(stream_worker and stream_worker.connected),
        "stream_reconnect_count": stream_worker.reconnect_count if stream_worker else 0,
        "quality_metrics": processor.quality_status(),
    }


@router.post("/backfill/cycle")
async def run_historical_backfill_cycle(
    request: Request,
    x_backfill_timestamp: str | None = Header(
        default=None, alias="X-Backfill-Timestamp"
    ),
    x_backfill_signature: str | None = Header(
        default=None, alias="X-Backfill-Signature"
    ),
):
    """Run one bounded historical batch authenticated by a short-lived HMAC signature."""
    settings = request.app.state.settings
    configured_token = settings.backfill_admin_token
    if configured_token is None or not configured_token.get_secret_value():
        raise HTTPException(
            status_code=503,
            detail="Scheduled historical backfill is not configured.",
        )

    # Keep the externally-triggered endpoint narrow: one tiny, fixed JSON body,
    # a short timestamp window, and an HMAC signature. The shared secret itself
    # never travels through pg_net's queued HTTP headers.
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > BACKFILL_SIGNATURE_MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail="Backfill request body is too large.")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid Content-Length.") from exc
    raw_body = await request.body()
    if len(raw_body) > BACKFILL_SIGNATURE_MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Backfill request body is too large.")

    try:
        payload = json.loads(raw_body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=403, detail="Invalid backfill schedule signature.") from exc
    if payload != BACKFILL_SIGNATURE_BODY:
        raise HTTPException(status_code=403, detail="Invalid backfill schedule signature.")

    if (
        not x_backfill_timestamp
        or not x_backfill_timestamp.isascii()
        or not x_backfill_timestamp.isdecimal()
        or len(x_backfill_timestamp) > 12
        or not x_backfill_signature
        or len(x_backfill_signature) != 64
    ):
        raise HTTPException(status_code=403, detail="Invalid backfill schedule signature.")

    timestamp_seconds = int(x_backfill_timestamp)
    now_seconds = int(time.time())
    if abs(now_seconds - timestamp_seconds) > BACKFILL_SIGNATURE_MAX_AGE_SECONDS:
        raise HTTPException(status_code=403, detail="Expired backfill schedule signature.")

    # PostgreSQL jsonb::text uses the same stable key ordering and whitespace as
    # this canonical representation for the fixed ASCII payload above.
    canonical_body = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    if raw_body != canonical_body:
        raise HTTPException(status_code=403, detail="Invalid backfill schedule signature.")
    signed_message = x_backfill_timestamp.encode("ascii") + b"." + canonical_body
    expected_signature = hmac.new(
        configured_token.get_secret_value().encode("utf-8"),
        signed_message,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(x_backfill_signature.lower(), expected_signature):
        raise HTTPException(status_code=403, detail="Invalid backfill schedule signature.")

    worker = getattr(request.app.state, "market_data_backfill_worker", None)
    if worker is None:
        raise HTTPException(status_code=503, detail="Historical backfill worker is unavailable.")
    # A full readiness scan plus a 12-task exchange batch can take longer than
    # pg_net's request timeout. Acknowledge the signed trigger immediately, then
    # run the bounded work as a tracked application task. Repeated cron deliveries
    # receive 202/already_running rather than opening a second cycle.
    active_task = getattr(request.app.state, "market_data_backfill_cycle_task", None)
    if active_task is not None and not active_task.done():
        current = getattr(request.app.state, "market_data_backfill_cycle_status", {})
        return JSONResponse(
            status_code=202,
            content={
                "status": "already_running",
                "run_id": current.get("run_id"),
            },
            headers={"Retry-After": "60"},
        )

    started_at_ms = int(time.time() * 1000)
    run_id = str(started_at_ms)
    request.app.state.market_data_backfill_cycle_status = {
        "status": "running",
        "run_id": run_id,
        "started_at_ms": started_at_ms,
    }
    task = asyncio.create_task(
        _run_backfill_cycle_background(
            request.app.state, worker, run_id, started_at_ms
        ),
        name="authenticated-historical-backfill-cycle",
    )
    request.app.state.market_data_backfill_cycle_task = task
    return JSONResponse(
        status_code=202,
        content={
            "status": "accepted",
            "run_id": run_id,
            "max_tasks_per_cycle": getattr(worker, "max_tasks_per_cycle", 12),
        },
        headers={"Retry-After": "60"},
    )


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
