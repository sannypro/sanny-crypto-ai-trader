"""Read-only Bitbank JPY market-wide scanner API."""
import asyncio

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError, BitbankMarketCatalogClient
from sanny_crypto.exchange.bitbank.client import BitbankAPIError, BitbankPublicClient
from sanny_crypto.scanner.engine import MarketScannerEngine
from sanny_crypto.scanner.models import MarketScannerResponse

router = APIRouter(prefix="/scanner", tags=["market-scanner"])


@router.get("/bitbank/jpy", response_model=MarketScannerResponse)
async def scan_bitbank_jpy(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
):
    market_client: BitbankPublicClient = request.app.state.bitbank_public_client
    catalog_client: BitbankMarketCatalogClient = request.app.state.bitbank_catalog_client
    engine: MarketScannerEngine = request.app.state.market_scanner_engine
    try:
        pairs, statuses, tickers = await asyncio.gather(
            catalog_client.get_pairs(),
            catalog_client.get_statuses(),
            market_client.get_tickers(quote_currency="JPY"),
        )
        return engine.scan(pairs, statuses, tickers, quote_currency="JPY", limit=limit)
    except (BitbankCatalogError, BitbankAPIError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
