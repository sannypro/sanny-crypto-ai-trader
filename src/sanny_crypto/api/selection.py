"""Market-wide walk-forward selector over dynamic Bitbank JPY spot candidates."""
import asyncio

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import BitbankAPIError
from sanny_crypto.selection.models import WalkForwardSelectionResponse

router = APIRouter(prefix="/selection", tags=["walk-forward-selection"])


@router.get("/market-wide", response_model=WalkForwardSelectionResponse)
async def select_market_wide(
    request: Request,
    max_pairs: int = Query(default=3, ge=1, le=3),
    candle_limit: int = Query(default=12000, ge=9600, le=12000),
):
    catalog = request.app.state.bitbank_catalog_client
    market_client = request.app.state.bitbank_public_client
    scanner = request.app.state.market_scanner_engine
    try:
        pairs, statuses, tickers = await asyncio.gather(
            catalog.get_pairs(), catalog.get_statuses(),
            market_client.get_tickers(quote_currency="JPY"),
        )
    except (BitbankCatalogError, BitbankAPIError) as exc:
        raise HTTPException(status_code=502, detail="Could not refresh Bitbank JPY market universe.") from exc

    scan = scanner.scan(pairs, statuses, tickers, quote_currency="JPY", limit=200)
    eligible = [candidate for candidate in scan.candidates if candidate.state == "eligible"][:max_pairs]
    pair_metadata = {item.name.lower(): item for item in pairs}
    service = request.app.state.walk_forward_selection_service
    return await service.select(
        [item.pair for item in eligible],
        pair_metadata=pair_metadata,
        total_scanner_eligible_pairs=scan.eligible_count,
        limit=candle_limit,
    )
