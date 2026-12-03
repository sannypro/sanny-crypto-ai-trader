"""Read-only multi-timeframe strategy research endpoint."""
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import InvalidPairError, normalize_pair
from sanny_crypto.strategy.service import StrategyResearchService

router = APIRouter(prefix="/strategy", tags=["strategy-research"])


@router.get("/research/{pair}")
async def research_strategy(
    pair: str,
    request: Request,
    limit: int = Query(default=200, ge=60, le=1000),
):
    service: StrategyResearchService = request.app.state.strategy_research_service
    catalog = request.app.state.bitbank_catalog_client
    try:
        normalized_pair = normalize_pair(pair)
    except InvalidPairError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    fee_bps = request.app.state.strategy_assumed_taker_fee_bps_per_side
    fee_source = "configured_assumption"
    try:
        pairs = await catalog.get_pairs()
        selected = next((item for item in pairs if item.name.lower() == normalized_pair), None)
        if selected and selected.taker_fee_rate_quote is not None:
            fee_bps = selected.taker_fee_rate_quote * Decimal("10000")
            fee_source = "bitbank_pair_metadata"
    except BitbankCatalogError:
        pass
    try:
        return await service.research(
            normalized_pair, limit=limit, fee_bps_per_side=fee_bps, fee_source=fee_source,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
