"""Read-only order-book microstructure endpoint for shortlisted Bitbank pairs."""
import asyncio
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import BitbankAPIError, BitbankPublicClient
from sanny_crypto.microstructure.engine import OrderBookMicrostructureEngine
from sanny_crypto.microstructure.models import MicrostructureCandidate, MicrostructureResponse
from sanny_crypto.scanner.engine import MarketScannerEngine

router = APIRouter(prefix="/microstructure", tags=["market-microstructure"])


@router.get("/bitbank/jpy", response_model=MicrostructureResponse)
async def get_bitbank_microstructure(
    request: Request,
    notional_jpy: Decimal = Query(default=Decimal("10000"), gt=0, le=Decimal("10000000")),
    limit: int = Query(default=10, ge=1, le=20),
):
    market_client: BitbankPublicClient = request.app.state.bitbank_public_client
    catalog_client = request.app.state.bitbank_catalog_client
    scanner: MarketScannerEngine = request.app.state.market_scanner_engine
    engine: OrderBookMicrostructureEngine = request.app.state.order_book_microstructure_engine
    processor = request.app.state.market_data_processor
    try:
        pairs, statuses, tickers = await asyncio.gather(
            catalog_client.get_pairs(), catalog_client.get_statuses(),
            market_client.get_tickers(quote_currency="JPY"),
        )
        shortlist = scanner.scan(pairs, statuses, tickers, quote_currency="JPY", limit=200)
    except (BitbankCatalogError, BitbankAPIError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    eligible = [item for item in shortlist.candidates if item.state == "eligible"][:limit]
    semaphore = asyncio.Semaphore(3)

    async def inspect(candidate) -> MicrostructureCandidate:
        async with semaphore:
            try:
                book = await market_client.get_depth(candidate.pair)
                if book.timestamp is not None:
                    try:
                        await processor.ingest_order_book(book, source="rest")
                    except ValueError:
                        pass
                reference_mid = (
                    (candidate.best_bid + candidate.best_ask) / Decimal("2")
                    if candidate.best_bid is not None and candidate.best_ask is not None
                    else None
                )
                return engine.analyze(
                    book, requested_notional_jpy=notional_jpy,
                    reference_mid_price=reference_mid,
                )
            except (BitbankAPIError, ValueError) as exc:
                return MicrostructureCandidate(
                    pair=candidate.pair, state="unavailable",
                    requested_notional_jpy=notional_jpy,
                    state_flags=[f"depth_request_failed:{type(exc).__name__}"],
                )

    results = await asyncio.gather(*(inspect(candidate) for candidate in eligible))
    return MicrostructureResponse(
        generated_at_ms=shortlist.generated_at_ms, requested_notional_jpy=notional_jpy,
        universe_eligible_count=shortlist.eligible_count, snapshots_requested=len(eligible),
        snapshots_received=sum(item.book_timestamp_ms is not None for item in results),
        ready_count=sum(item.state == "ready" for item in results),
        rejected_count=sum(item.state == "rejected" for item in results),
        unavailable_count=sum(item.state == "unavailable" for item in results),
        maximum_book_age_seconds=engine.maximum_book_age_seconds,
        maximum_slippage_bps=engine.maximum_slippage_bps,
        maximum_ticker_dislocation_bps=engine.maximum_ticker_dislocation_bps,
        candidates=results,
    )
