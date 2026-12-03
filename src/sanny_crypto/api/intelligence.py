"""Read-only market-intelligence API."""

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.models import CandleInterval
from sanny_crypto.intelligence.service import MarketIntelligenceService


router = APIRouter(prefix="/intelligence", tags=["market-intelligence"])


@router.get("/market/{pair}")
async def get_market_intelligence(
    pair: str,
    request: Request,
    interval: CandleInterval = Query(default="1min"),
    limit: int = Query(default=200, ge=50, le=1000),
):
    service: MarketIntelligenceService = request.app.state.market_intelligence_service
    try:
        return await service.analyze(pair, interval, limit=limit)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
