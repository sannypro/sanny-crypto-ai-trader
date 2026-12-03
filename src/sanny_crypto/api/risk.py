"""Read-only paper portfolio risk evaluation; never submits an exchange order."""
import asyncio
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Request

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import InvalidPairError, normalize_pair
from sanny_crypto.risk.models import (
    RiskControlsResponse,
    RiskEvaluationRequest,
    RiskEvaluationResponse,
)

router = APIRouter(prefix="/risk", tags=["portfolio-risk"])


@router.get("/controls", response_model=RiskControlsResponse)
async def get_risk_controls(request: Request):
    engine = request.app.state.portfolio_risk_engine
    settings = request.app.state.settings
    return RiskControlsResponse(
        trading_mode=settings.trading_mode,
        live_trading_enabled=settings.live_trading_enabled,
        kill_switch_enabled=engine.kill_switch_enabled,
        risk_per_trade_pct=engine.risk_per_trade_pct,
        maximum_daily_loss_pct=engine.maximum_daily_loss_pct,
        maximum_position_pct=engine.maximum_position_pct,
        maximum_portfolio_exposure_pct=engine.maximum_portfolio_exposure_pct,
        maximum_open_positions=engine.maximum_open_positions,
        maximum_trades_per_day=engine.maximum_trades_per_day,
        maximum_consecutive_losses=engine.maximum_consecutive_losses,
        loss_cooldown_seconds=engine.loss_cooldown_seconds,
        minimum_order_notional_jpy=engine.minimum_order_notional_jpy,
        minimum_reward_risk_ratio=engine.minimum_reward_risk_ratio,
    )


@router.post("/evaluate", response_model=RiskEvaluationResponse)
async def evaluate_risk(request: Request, payload: RiskEvaluationRequest):
    try:
        pair = normalize_pair(payload.pair)
    except InvalidPairError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    catalog = request.app.state.bitbank_catalog_client
    try:
        pair_rows, status_rows = await asyncio.gather(
            catalog.get_pairs(), catalog.get_statuses()
        )
    except BitbankCatalogError as exc:
        raise HTTPException(status_code=502, detail="Cannot verify current Bitbank pair metadata/status.") from exc
    pair_info = next((item for item in pair_rows if item.name.lower() == pair), None)
    pair_status = next((item for item in status_rows if item.pair.lower() == pair), None)
    result = request.app.state.portfolio_risk_engine.evaluate(
        payload.model_copy(update={"pair": pair}),
        pair_info=pair_info,
        pair_status=pair_status,
    )
    return result
