"""Authenticated, read-only Bitbank account asset endpoint."""
import time

from fastapi import APIRouter, Depends, HTTPException, Request

from sanny_crypto.api.paper import require_dashboard_auth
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
    return {
        "source": "bitbank_private_read_only",
        "read_only": True,
        "live_trading_enabled": False,
        "generated_at_ms": int(time.time() * 1000),
        "assets": assets,
    }
