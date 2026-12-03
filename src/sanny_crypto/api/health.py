"""Health endpoints; deliberately independent of exchange connectivity."""

from fastapi import APIRouter

from sanny_crypto import __version__
from sanny_crypto.config import get_settings

router = APIRouter(tags=["system"])


@router.get("/health")
def health() -> dict[str, str | bool]:
    settings = get_settings()
    return {
        "status": "ok",
        "service": settings.app_name,
        "version": __version__,
        "trading_mode": settings.trading_mode,
        "live_trading_enabled": settings.live_trading_enabled,
    }
