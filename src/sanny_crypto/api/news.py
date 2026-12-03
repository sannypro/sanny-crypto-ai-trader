"""Read-only news ingestion and event triage endpoints."""
from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.news.models import NewsArticle, NewsIngestResponse
from sanny_crypto.news.service import NewsIntelligenceService, NewsRefreshCooldownError

router = APIRouter(prefix="/news", tags=["news-intelligence"])


@router.post("/ingest", response_model=NewsIngestResponse)
async def ingest_news(request: Request):
    service: NewsIntelligenceService = request.app.state.news_intelligence_service
    try:
        return await service.refresh()
    except NewsRefreshCooldownError as exc:
        raise HTTPException(
            status_code=429, detail=str(exc),
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc


@router.get("/articles", response_model=list[NewsArticle])
async def get_news_articles(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    asset: str | None = Query(default=None, min_length=2, max_length=12),
    impact: str | None = Query(default=None, pattern="^(critical|high|medium|low|unclassified)$"),
):
    service: NewsIntelligenceService = request.app.state.news_intelligence_service
    try:
        return await service.list_recent(limit=limit, asset=asset, impact=impact)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
