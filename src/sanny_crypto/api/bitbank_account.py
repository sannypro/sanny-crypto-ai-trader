"""Authenticated, read-only Bitbank account asset endpoint."""
import asyncio
import time
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request

from sanny_crypto.api.paper import require_dashboard_auth
from sanny_crypto.exchange.bitbank.client import BitbankAPIError
from sanny_crypto.exchange.bitbank.private_client import BitbankPrivateAPIError

router = APIRouter(prefix="/bitbank/account", tags=["bitbank-account"])


@router.get("/assets", dependencies=[Depends(require_dashboard_auth)])
async def get_bitbank_account_assets(request: Request) -> dict:
    """Return non-zero asset balances from the user's Bitbank account."""
    client = getattr(request.app.state, "bitbank_private_client", None)
    if client is None:
        raise HTTPException(
            status_code=503,
            detail="Bitbank private read-only API is not configured.",
        )
    try:
        assets = await client.get_assets()
    except BitbankPrivateAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    # Best-effort public JPY marks. The private client remains read-only and
    # no private balance is sent to the public market-data provider.
    public_client = getattr(request.app.state, "bitbank_public_client", None)
    semaphore = asyncio.Semaphore(2)

    async def add_jpy_mark(asset: dict) -> dict:
        symbol = str(asset.get("asset", "")).lower()
        total = Decimal(str(asset.get("total_amount", "0")))
        if symbol == "jpy":
            return {**asset, "jpy_price": "1", "jpy_value": str(total)}
        if public_client is None or not symbol:
            return {**asset, "jpy_price": None, "jpy_value": None}
        try:
            async with semaphore:
                ticker = await public_client.get_ticker(f"{symbol}_jpy")
            price = Decimal(str(ticker.last))
            return {
                **asset,
                "jpy_price": str(price),
                "jpy_value": str(total * price),
            }
        except (BitbankAPIError, ValueError, ArithmeticError):
            return {**asset, "jpy_price": None, "jpy_value": None}

    assets = await asyncio.gather(*(add_jpy_mark(asset) for asset in assets))
    return {
        "source": "bitbank_private_read_only",
        "read_only": True,
        "live_trading_enabled": False,
        "generated_at_ms": int(time.time() * 1000),
        "assets": assets,
    }
