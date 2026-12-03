"""Read-only Bitbank market-data routes with normalized ingestion."""

from collections.abc import AsyncIterator
from hmac import compare_digest

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.client import (
    BitbankAPIError,
    BitbankPublicClient,
    InvalidPairError,
)
from sanny_crypto.exchange.bitbank.models import CandleInterval
from sanny_crypto.market_data.backfill import HistoricalBackfillResponse, HistoricalCandleBackfill
from sanny_crypto.market_data.processor import MarketDataProcessor


router = APIRouter(prefix="/market/bitbank", tags=["market-data"])


async def get_bitbank_client(request: Request) -> AsyncIterator[BitbankPublicClient]:
    client: BitbankPublicClient = request.app.state.bitbank_public_client
    yield client


def _translate_error(error: Exception) -> HTTPException:
    if isinstance(error, InvalidPairError):
        return HTTPException(status_code=422, detail=str(error))
    if isinstance(error, ValueError):
        return HTTPException(status_code=422, detail=str(error))
    if isinstance(error, BitbankAPIError):
        return HTTPException(
            status_code=502,
            detail={
                "message": str(error),
                "exchange_status": error.status_code,
                "exchange_error_code": error.api_code,
            },
        )
    return HTTPException(status_code=502, detail="Bitbank market-data request failed.")


def _processor(request: Request) -> MarketDataProcessor:
    return request.app.state.market_data_processor


@router.get("/pairs")
async def list_market_pairs(
    request: Request,
    quote: str = Query(default="JPY", min_length=2, max_length=10),
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        tickers = await client.get_tickers(quote_currency=quote)
        processor = _processor(request)
        for ticker in tickers:
            await processor.ingest_ticker(ticker, source="rest")
        return tickers
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc


@router.get("/ticker/{pair}")
async def get_ticker(
    pair: str,
    request: Request,
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        ticker = await client.get_ticker(pair)
        await _processor(request).ingest_ticker(ticker, source="rest")
        return ticker
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc


@router.get("/depth/{pair}")
async def get_order_book(
    pair: str,
    request: Request,
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        order_book = await client.get_depth(pair)
        await _processor(request).ingest_order_book(order_book, source="rest")
        return order_book
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc


@router.get("/transactions/{pair}")
async def get_transactions(
    pair: str,
    request: Request,
    date: str | None = Query(default=None, pattern=r"^\d{8}$"),
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        transactions = await client.get_transactions(pair, date=date)
        source = "rest_historical" if date else "rest"
        await _processor(request).ingest_transactions(pair, transactions, source=source)
        return transactions
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc


@router.get("/candlesticks/{pair}")
async def get_candlesticks(
    pair: str,
    request: Request,
    interval: CandleInterval = Query(default="1min"),
    date: str | None = Query(default=None),
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        candles = await client.get_candlesticks(pair, interval, date=date)
        await _processor(request).ingest_candles(candles, source="rest_historical")
        return candles
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc



@router.post("/backfill/{pair}", response_model=HistoricalBackfillResponse)
async def backfill_historical_candles(
    pair: str,
    request: Request,
    start_date: str = Query(..., pattern=r"^\d{8}$"),
    end_date: str = Query(..., pattern=r"^\d{8}$"),
    backfill_token: str | None = Header(default=None, alias="X-Backfill-Token"),
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    """Backfill up to 14 calendar days of 1m/5m/15m public OHLCV history."""
    settings = request.app.state.settings
    expected_token = (
        settings.backfill_admin_token.get_secret_value()
        if settings.backfill_admin_token is not None
        else ""
    )
    if not expected_token:
        raise HTTPException(
            status_code=503,
            detail="Historical backfill is disabled. Configure BACKFILL_ADMIN_TOKEN first.",
        )
    if backfill_token is None or not compare_digest(expected_token, backfill_token):
        raise HTTPException(status_code=403, detail="Invalid backfill authorization token.")
    service = HistoricalCandleBackfill(
        client,
        _processor(request),
        timezone_name=settings.default_timezone,
        request_spacing_seconds=0.15,
    )
    try:
        return await service.run(pair, start_date=start_date, end_date=end_date)
    except (InvalidPairError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
