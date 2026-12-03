"""Read-only technical-analysis endpoints backed by stored market candles."""

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.analysis.service import TechnicalAnalysisService
from sanny_crypto.exchange.bitbank.models import CandleInterval


router = APIRouter(prefix="/analysis", tags=["technical-analysis"])


@router.get("/indicators/{pair}")
async def get_technical_indicators(
    pair: str,
    request: Request,
    interval: CandleInterval = Query(default="1min"),
    limit: int = Query(default=200, ge=50, le=1000),
):
    service: TechnicalAnalysisService = request.app.state.technical_analysis_service
    try:
        return await service.analyze(pair, interval, limit=limit)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
