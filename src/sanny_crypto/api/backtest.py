"""Historical replay and stress-test API; no trading execution."""
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import InvalidPairError, normalize_pair
from sanny_crypto.strategy.models import StrategyName

router = APIRouter(prefix="/backtest", tags=["backtesting"])


@router.get("/run/{pair}")
async def run_backtest(
    pair: str,
    request: Request,
    strategy: StrategyName = Query(default="trend_pullback"),
    initial_capital_jpy: Decimal = Query(default=Decimal("100000"), gt=0, le=Decimal("1000000000")),
    limit: int = Query(default=2000, ge=60, le=12000),
    max_holding_bars: int = Query(default=30, ge=1, le=1440),
):
    try:
        normalized_pair = normalize_pair(pair)
    except InvalidPairError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    settings = request.app.state.settings
    fee_bps = settings.strategy_assumed_taker_fee_bps_per_side
    fee_source = "configured_assumption"
    quantity_step = Decimal("0.00000001")
    try:
        pair_rows = await request.app.state.bitbank_catalog_client.get_pairs()
        pair_info = next((item for item in pair_rows if item.name.lower() == normalized_pair), None)
        if pair_info is not None:
            if pair_info.taker_fee_rate_quote is not None:
                fee_bps = pair_info.taker_fee_rate_quote * Decimal("10000")
                fee_source = "bitbank_pair_metadata"
            if pair_info.unit_amount > 0:
                quantity_step = pair_info.unit_amount
    except BitbankCatalogError:
        pass

    try:
        service = request.app.state.backtest_service
        return await service.run(
            normalized_pair, strategy,
            limit=limit,
            initial_capital_jpy=initial_capital_jpy,
            taker_fee_bps_per_side=fee_bps,
            slippage_bps_per_side=settings.strategy_slippage_buffer_bps_per_side,
            spread_cost_buffer_bps=settings.strategy_spread_cost_buffer_bps,
            quantity_step=quantity_step,
            max_holding_bars=max_holding_bars,
            fee_source=fee_source,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
