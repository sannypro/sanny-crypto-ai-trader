"""Paper-only portfolio risk evaluation API; no execution functionality."""
from fastapi import APIRouter, HTTPException, Request

from sanny_crypto.risk.models import RiskEvaluationRequest, RiskEvaluationResponse

router = APIRouter(prefix="/risk", tags=["portfolio-risk"])


@router.post("/evaluate", response_model=RiskEvaluationResponse)
async def evaluate_portfolio_risk(
    payload: RiskEvaluationRequest,
    request: Request,
):
    settings = request.app.state.settings
    engine = request.app.state.portfolio_risk_engine
    paper_mode = settings.trading_mode == "paper" and not settings.live_trading_enabled
    try:
        return engine.evaluate(
            payload.portfolio, payload.candidate,
            now_ms=payload.now_ms, paper_mode=paper_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
