import asyncio
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest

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
async def test_cpu_bound_walk_forward_evaluation_does_not_block_event_loop(monkeypatch):
    from sanny_crypto.selection.coverage import SelectionDataReadiness

    monkeypatch.setattr(
        SelectionDataReadiness,
        "evaluate",
        lambda self, pair, frames, *, now_ms: SimpleNamespace(
            eligible_for_walk_forward=True,
            blocking_reasons=[],
        ),
    )

    class SlowEngine(FakeWalkForwardEngine):
        def evaluate_pair(self, pair, frames, **kwargs):
            time.sleep(0.08)
            return super().evaluate_pair(pair, frames, **kwargs)

    service = WalkForwardSelectionService(
        FakeHistory(), SlowEngine(),
        fallback_taker_fee_bps_per_side=Decimal("12"),
        slippage_bps_per_side=Decimal("5"),
        spread_cost_buffer_bps=Decimal("10"),
        initial_capital_jpy=Decimal("100000"),
    )
    marker = asyncio.Event()

    async def event_loop_marker():
        await asyncio.sleep(0.01)
        marker.set()

    marker_task = asyncio.create_task(event_loop_marker())
    await service.select(
        ["btc_jpy"], pair_metadata={},
        total_scanner_eligible_pairs=1,
    )
    assert marker.is_set()
    await marker_task



@pytest.mark.asyncio
async def test_walk_forward_service_passes_decimal_fee_and_quantity_step():
    pair = BitbankPairInfo(
        name="btc_jpy", base_asset="btc", quote_asset="jpy",
        taker_fee_rate_quote="0.0012", unit_amount="0.0001",
        is_enabled=True, stop_order=False, stop_order_and_cancel=False,
        stop_buy_order=False, stop_sell_order=False,
    )
    selection_engine = FakeWalkForwardEngine()
    service = WalkForwardSelectionService(
        FakeHistory(), selection_engine,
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
    assert selection_engine.evaluate_calls == 0



@pytest.mark.asyncio
async def test_walk_forward_service_skips_full_history_load_when_summary_is_not_ready():
    class SummaryOnlyHistory:
        async def get_readiness_summary(self, pair, *, now_ms, required_counts):
            assert pair == "btc_jpy"
            return {
                interval: {
                    "candle_count": 0,
                    "first_ts": None,
                    "last_ts": None,
                    "invalid_or_unclosed_count": 0,
                    "invalid_ohlc_count": 0,
                    "gap_count": 0,
                    "non_monotonic_count": 0,
                }
                for interval in ("1min", "5min", "15min")
            }

        async def load_frames(self, *args, **kwargs):
            raise AssertionError("not-ready pairs must not load full candle history")

    engine = FakeWalkForwardEngine()
    service = WalkForwardSelectionService(
        SummaryOnlyHistory(), engine,
        fallback_taker_fee_bps_per_side=Decimal("12"),
        slippage_bps_per_side=Decimal("5"),
        spread_cost_buffer_bps=Decimal("10"),
        initial_capital_jpy=Decimal("100000"),
    )
    result = await service.select(
        ["btc_jpy"], pair_metadata={},
        total_scanner_eligible_pairs=1,
    )
    assert result.candidates[0].state == "insufficient_data"
    assert result.candidates[0].reasons
    assert engine.evaluate_calls == 0
