import pytest

from decimal import Decimal
from datetime import datetime, timedelta, timezone

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo
from sanny_crypto.selection.service import WalkForwardSelectionService


class FakeHistory:
    async def load_frames(self, pair, *, limit=1000):
        return {"1min": [], "5min": [], "15min": []}


class FakeWalkForwardEngine:
    def __init__(self):
        self.evaluate_calls = 0

    def evaluate_pair(self, pair, frames, **kwargs):
        self.evaluate_calls += 1
        assert isinstance(kwargs["quantity_step"], Decimal)
        assert isinstance(kwargs["taker_fee_bps_per_side"], Decimal)
        from sanny_crypto.selection.models import AssetStrategyCandidate
        return AssetStrategyCandidate(
            pair=pair, state="insufficient_data", folds_evaluated=0,
            folds_passed=0, reasons=["insufficient_test_history"],
        )

    def select_market(self, candidates, *, generated_at_ms, total_scanner_eligible_pairs):
        from sanny_crypto.selection.engine import WalkForwardSelectionEngine
        return WalkForwardSelectionEngine().select_market(
            candidates, generated_at_ms=generated_at_ms,
            total_scanner_eligible_pairs=total_scanner_eligible_pairs,
        )


@pytest.mark.asyncio
async def test_walk_forward_service_passes_decimal_fee_and_quantity_step():
    pair = BitbankPairInfo(
        name="btc_jpy", base_asset="btc", quote_asset="jpy",
        taker_fee_rate_quote="0.0012", unit_amount="0.0001",
        is_enabled=True, stop_order=False, stop_order_and_cancel=False,
        stop_buy_order=False, stop_sell_order=False,
    )
    service = WalkForwardSelectionService(
        FakeHistory(), FakeWalkForwardEngine(),
        fallback_taker_fee_bps_per_side=Decimal("12"),
        slippage_bps_per_side=Decimal("5"),
        spread_cost_buffer_bps=Decimal("10"),
        initial_capital_jpy=Decimal("100000"),
    )
    result = await service.select(
        ["btc_jpy"], pair_metadata={"btc_jpy": pair},
        total_scanner_eligible_pairs=1,
    )
    assert result.no_trade_recommendation is True
    assert result.candidates[0].state == "insufficient_data"
    assert result.candidates[0].reasons

