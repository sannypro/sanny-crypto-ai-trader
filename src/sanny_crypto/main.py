"""FastAPI application entry point and managed client lifecycle."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from sanny_crypto.api.health import router as health_router
from sanny_crypto.api.market import router as market_router
from sanny_crypto.config import get_settings
from sanny_crypto.exchange.bitbank.client import BitbankPublicClient


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings = get_settings()
    client = BitbankPublicClient(settings=settings)
    application.state.bitbank_public_client = client
    try:
        yield
    finally:
        await client.aclose()


settings = get_settings()
app = FastAPI(title=settings.app_name, version="0.2.0", lifespan=lifespan)
app.include_router(health_router, prefix=settings.api_prefix)
app.include_router(market_router, prefix=settings.api_prefix)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": settings.app_name,
        "docs": "/docs",
        "health": f"{settings.api_prefix}/health",
        "market_data": f"{settings.api_prefix}/market/bitbank",
    }
