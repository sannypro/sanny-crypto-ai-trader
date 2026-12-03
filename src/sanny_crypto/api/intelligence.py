"""Read-only market-intelligence API."""

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.models import CandleInterval
from sanny_crypto.intelligence.gemini import (
    GeminiInterpretationError,
    GeminiNotConfiguredError,
)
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


@router.get("/interpret/{pair}")
async def get_gemini_market_interpretation(
    pair: str,
    request: Request,
    interval: CandleInterval = Query(default="1min"),
    limit: int = Query(default=200, ge=50, le=1000),
):
    service: MarketIntelligenceService = request.app.state.market_intelligence_service
    interpreter = request.app.state.gemini_market_interpreter
    if not interpreter.is_configured:
        raise HTTPException(
            status_code=503,
            detail="GEMINI_API_KEY is not configured.",
        )
    try:
        analysis = await service.analyze(pair, interval, limit=limit)
        interpretation = await interpreter.interpret(analysis)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except GeminiNotConfiguredError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GeminiInterpretationError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return {
        "pair": analysis.pair,
        "interval": analysis.interval,
        "model": interpreter.model,
        "analysis": analysis,
        "interpretation": interpretation,
        "note": "AI explanation only; the deterministic analysis remains authoritative.",
    }
