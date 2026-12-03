"""Read-only paper account and virtual-ledger inspection endpoints."""

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.paper.models import PaperPortfolioResponse

router = APIRouter(prefix="/paper", tags=["paper-trading"])


@router.get("/portfolio", response_model=PaperPortfolioResponse)
async def get_paper_portfolio(
    request: Request,
    limit: int = Query(default=25, ge=1, le=100),
) -> PaperPortfolioResponse:
    """Return virtual cash, open positions and recent simulated-fill history."""
    try:
        return await request.app.state.paper_ledger_repository.get_portfolio_snapshot(limit=limit)
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper account is not initialized.") from exc
