"""Read-only Bitbank market-data HTTP routes."""

from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.client import (
    BitbankAPIError,
    BitbankPublicClient,
    InvalidPairError,
)
from sanny_crypto.exchange.bitbank.models import CandleInterval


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


@router.get("/pairs")
async def list_market_pairs(
    quote: str = Query(default="JPY", min_length=2, max_length=10),
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        return await client.get_tickers(quote_currency=quote)
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc


@router.get("/ticker/{pair}")
async def get_ticker(
    pair: str,
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        return await client.get_ticker(pair)
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc


@router.get("/depth/{pair}")
async def get_order_book(
    pair: str,
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        return await client.get_depth(pair)
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc


@router.get("/transactions/{pair}")
async def get_transactions(
    pair: str,
    date: str | None = Query(default=None, pattern=r"^\d{8}$"),
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        return await client.get_transactions(pair, date=date)
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc


@router.get("/candlesticks/{pair}")
async def get_candlesticks(
    pair: str,
    interval: CandleInterval = Query(default="1min"),
    date: str | None = Query(default=None),
    client: BitbankPublicClient = Depends(get_bitbank_client),
):
    try:
        return await client.get_candlesticks(pair, interval, date=date)
    except (BitbankAPIError, InvalidPairError, ValueError) as exc:
        raise _translate_error(exc) from exc
