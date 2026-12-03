"""FastAPI application entry point and managed service lifecycle."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from sanny_crypto.analysis.service import TechnicalAnalysisService
from sanny_crypto.api.analysis import router as analysis_router
from sanny_crypto.api.health import router as health_router
from sanny_crypto.api.intelligence import router as intelligence_router
from sanny_crypto.api.market import router as market_router
from sanny_crypto.api.market_data import router as market_data_router
from sanny_crypto.config import get_settings
from sanny_crypto.exchange.bitbank.client import BitbankPublicClient
from sanny_crypto.intelligence.gemini import GeminiMarketInterpreter
from sanny_crypto.intelligence.service import MarketIntelligenceService
from sanny_crypto.market_data.processor import MarketDataProcessor
from sanny_crypto.market_data.storage import SQLAlchemyMarketEventRepository
from sanny_crypto.market_data.stream_worker import BitbankStreamIngestor


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings = get_settings()
    client = BitbankPublicClient(settings=settings)
    repository = SQLAlchemyMarketEventRepository(settings.database_url)
    await repository.initialize()
    processor = MarketDataProcessor(repository)

    application.state.settings = settings
    application.state.bitbank_public_client = client
    application.state.market_event_repository = repository
    application.state.market_data_processor = processor
    application.state.technical_analysis_service = TechnicalAnalysisService(repository)
    application.state.market_intelligence_service = MarketIntelligenceService(repository)
    application.state.gemini_market_interpreter = GeminiMarketInterpreter(
        settings.gemini_api_key,
        model=settings.gemini_model,
    )

    stream_task = None
    if settings.market_data_stream_enabled:
        worker = BitbankStreamIngestor(settings, processor)
        pairs = [pair.strip() for pair in settings.market_data_pairs.split(",") if pair.strip()]
        application.state.bitbank_stream_worker = worker
        stream_task = asyncio.create_task(worker.run(pairs), name="bitbank-public-market-stream")
    else:
        application.state.bitbank_stream_worker = None

    try:
        yield
    finally:
        if stream_task is not None:
            stream_task.cancel()
            try:
                await stream_task
            except asyncio.CancelledError:
                pass
        await client.aclose()
        await repository.close()


settings = get_settings()
app = FastAPI(title=settings.app_name, version="0.5.0", lifespan=lifespan)
app.include_router(health_router, prefix=settings.api_prefix)
app.include_router(market_router, prefix=settings.api_prefix)
app.include_router(market_data_router, prefix=settings.api_prefix)
app.include_router(analysis_router, prefix=settings.api_prefix)
app.include_router(intelligence_router, prefix=settings.api_prefix)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": settings.app_name,
        "docs": "/docs",
        "health": f"{settings.api_prefix}/health",
        "market_data": f"{settings.api_prefix}/market/bitbank",
        "normalized_events": f"{settings.api_prefix}/market-data/events",
        "technical_analysis": f"{settings.api_prefix}/analysis/indicators",
        "market_intelligence": f"{settings.api_prefix}/intelligence/market",
        "gemini_interpretation": f"{settings.api_prefix}/intelligence/interpret",
    }
