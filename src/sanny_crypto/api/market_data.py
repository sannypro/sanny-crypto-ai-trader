"""Read-only endpoints for stored, normalized market-data events."""

import asyncio
import hmac
import time

from fastapi import APIRouter, Header, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import BitbankAPIError
from sanny_crypto.market_data.processor import MarketDataProcessor
from sanny_crypto.selection.coverage import SelectionDataReadiness
from sanny_crypto.selection.models import (
    MarketWideReadinessCandidate,
    MarketWideReadinessResponse,
)


router = APIRouter(prefix="/market-data", tags=["normalized-market-data"])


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
    x_backfill_token: str | None = Header(default=None, alias="X-Backfill-Token"),
):
    """Run one bounded historical backfill batch from the authenticated scheduler."""
    settings = request.app.state.settings
    configured_token = settings.backfill_admin_token
    if configured_token is None or not configured_token.get_secret_value():
        raise HTTPException(
            status_code=503,
            detail="Scheduled historical backfill is not configured.",
        )
    expected = configured_token.get_secret_value()
    if not x_backfill_token or not hmac.compare_digest(x_backfill_token, expected):
        raise HTTPException(status_code=403, detail="Invalid backfill admin token.")

    worker = getattr(request.app.state, "market_data_backfill_worker", None)
    if worker is None:
        raise HTTPException(status_code=503, detail="Historical backfill worker is unavailable.")
    summary = await worker.run_cycle()
    return {
        "status": summary.get("state", "completed"),
        "summary": summary,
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
