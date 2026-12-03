"""Historical replay and stress-test API; no trading execution."""
from fastapi import APIRouter, Request

from sanny_crypto.backtest.engine import BacktestEngine
from sanny_crypto.backtest.models import BacktestRequest, BacktestRunResponse

router = APIRouter(prefix="/backtest", tags=["backtesting"])


@router.post("/simulate", response_model=BacktestRunResponse)
async def simulate_backtest(payload: BacktestRequest, request: Request):
    engine: BacktestEngine = request.app.state.backtest_engine
    return engine.run(payload)
