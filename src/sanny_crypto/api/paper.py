"""Read-only paper account and virtual-ledger inspection endpoints."""

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import BitbankAPIError

from sanny_crypto.paper.models import PaperEntryRequest, PaperExecutionOutcome, PaperPortfolioResponse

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



@router.post("/execute", response_model=PaperExecutionOutcome)
async def execute_paper_entry(
    request: Request,
    payload: PaperEntryRequest,
) -> PaperExecutionOutcome:
    """Run a risk-gated simulated BUY using fresh public market data; never submits an exchange order."""
    try:
        return await request.app.state.paper_execution_service.execute_entry(payload)
    except (BitbankAPIError, BitbankCatalogError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Fresh Bitbank public market data or pair metadata could not be verified; no paper fill was recorded.",
        ) from exc
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper portfolio is not initialized.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
