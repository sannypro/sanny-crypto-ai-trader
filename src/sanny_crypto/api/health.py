"""Health endpoints; deliberately independent of exchange connectivity."""

import asyncio
import logging

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import text

from sanny_crypto import __version__
from sanny_crypto.config import get_settings

router = APIRouter(tags=["system"])
LOGGER = logging.getLogger(__name__)
READINESS_TIMEOUT_SECONDS = 3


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

@router.get("/ready")
async def readiness(request: Request) -> dict[str, str]:
    """Check whether the shared application database pool can serve a simple query."""
    repository = getattr(request.app.state, "market_event_repository", None)
    engine = getattr(repository, "engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail="database_unavailable")

    try:
        # Do not let a readiness probe wait behind an exhausted pool indefinitely.
        async with asyncio.timeout(READINESS_TIMEOUT_SECONDS):
            async with engine.connect() as connection:
                database_status = await connection.scalar(text("SELECT 1"))
        if database_status != 1:
            raise RuntimeError("database readiness query returned an unexpected result")
    except Exception as exc:
        LOGGER.warning("Database readiness check failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail="database_unavailable") from exc

    return {"status": "ready", "database": "ok", "version": __version__}
