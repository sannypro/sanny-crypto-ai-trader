"""Read-only paper account and virtual-ledger inspection endpoints."""

import time
import secrets

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import BitbankAPIError

from sanny_crypto.paper.models import (
    PaperEntryRequest,
    PaperExecutionOutcome,
    PaperManageResponse,
    PaperPerformanceReport,
    PaperPortfolioResponse,
    PaperSchedulerStatus,
)

router = APIRouter(prefix="/paper", tags=["paper-trading"])


@router.get("/activity")
async def get_paper_activity(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    """Return bounded private decision explanations for the dashboard.

    Only structured assessments, independent Python validations, reason codes and
    execution summaries are exposed. Raw prompts, provider payloads and credentials
    are never returned.
    """
    configured_token = request.app.state.settings.paper_dashboard_token
    supplied_token = request.headers.get("x-paper-dashboard-token", "")
    if configured_token is None or not configured_token.get_secret_value():
        raise HTTPException(status_code=503, detail="Paper dashboard access is not configured.")
    if not secrets.compare_digest(supplied_token, configured_token.get_secret_value()):
        raise HTTPException(status_code=401, detail="Invalid dashboard access token.")
    repository = request.app.state.paper_ledger_repository
    try:
        decisions = await repository.list_recent_auto_entry_decisions(limit=limit)
        analytics = await repository.get_auto_entry_decision_analytics(
            now_ms=int(time.time() * 1000),
            timezone_name=request.app.state.settings.default_timezone,
            sample_limit=min(limit, 200),
        )
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper account is not initialized.") from exc
    return {
        "environment": "paper",
        "live_trading_enabled": False,
        "generated_at_ms": int(time.time() * 1000),
        "decisions": decisions,
        "analytics": analytics,
    }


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



@router.post("/manage", response_model=PaperManageResponse)
async def manage_paper_positions(request: Request) -> PaperManageResponse:
    """Evaluate stored paper exits and simulate reduce-only SELL fills from public market data."""
    try:
        return await request.app.state.paper_position_manager.manage_positions()
    except (BitbankAPIError, BitbankCatalogError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Fresh public market data or pair metadata is unavailable; no paper exit was recorded.",
        ) from exc
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper position controls or ledger are unavailable.") from exc



@router.get("/scheduler", response_model=PaperSchedulerStatus)
async def get_paper_scheduler_status(request: Request) -> PaperSchedulerStatus:
    """Return local scheduler health and shared database lease ownership."""
    return await request.app.state.paper_position_scheduler.status()



@router.get("/performance", response_model=PaperPerformanceReport)
async def get_paper_performance(request: Request) -> PaperPerformanceReport:
    """Return ledger-derived paper performance using fresh ticker marks for open positions."""
    try:
        return await request.app.state.paper_performance_service.get_report(
            now_ms=int(time.time() * 1000)
        )
    except BitbankAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail="Fresh market ticker data is unavailable; performance marks cannot be verified.",
        ) from exc
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper account is not initialized.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
