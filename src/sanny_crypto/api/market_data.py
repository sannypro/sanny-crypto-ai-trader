"""Read-only endpoints for stored, normalized market-data events."""

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.market_data.processor import MarketDataProcessor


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
