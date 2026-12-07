"""Apply walk-forward selection to scanner-eligible Bitbank spot pairs."""
import asyncio
import time
from decimal import Decimal

from sanny_crypto.backtest.service import BacktestService
from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo
from sanny_crypto.selection.coverage import SelectionDataReadiness
from sanny_crypto.selection.engine import WalkForwardSelectionEngine
from sanny_crypto.selection.models import AssetStrategyCandidate, WalkForwardSelectionResponse


class WalkForwardSelectionService:
    def __init__(
        self, backtest_service: BacktestService, selection_engine: WalkForwardSelectionEngine, *,
        fallback_taker_fee_bps_per_side: Decimal, slippage_bps_per_side: Decimal,
        spread_cost_buffer_bps: Decimal, initial_capital_jpy: Decimal,
    ) -> None:
        self.backtest_service = backtest_service
        self.selection_engine = selection_engine
        self.fallback_taker_fee_bps_per_side = fallback_taker_fee_bps_per_side
        self.slippage_bps_per_side = slippage_bps_per_side
        self.spread_cost_buffer_bps = spread_cost_buffer_bps
        self.initial_capital_jpy = initial_capital_jpy

    async def select(
        self, pairs: list[str], *, pair_metadata: dict[str, BitbankPairInfo],
        total_scanner_eligible_pairs: int, limit: int = 12000,
    ) -> WalkForwardSelectionResponse:
        semaphore = asyncio.Semaphore(2)

        async def evaluate(pair: str, scanner_rank: int) -> AssetStrategyCandidate:
            async with semaphore:
                try:
                    now_ms = int(time.time() * 1000)
                    summary_loader = getattr(
                        self.backtest_service, "get_readiness_summary", None,
                    )
                    summary = (
                        await summary_loader(
                            pair,
                            now_ms=now_ms,
                            required_counts={"1min": 9600, "5min": 1920, "15min": 640},
                        )
                        if callable(summary_loader) else None
                    )
                    if summary is not None:
                        readiness = SelectionDataReadiness().evaluate_summary(
                            pair, summary, now_ms=now_ms,
                        )
                        if not readiness.eligible_for_walk_forward:
                            return AssetStrategyCandidate(
                                pair=pair,
                                scanner_rank=scanner_rank,
                                state="insufficient_data",
                                folds_evaluated=0,
                                folds_passed=0,
                                reasons=readiness.blocking_reasons or [readiness.status],
                            )
                    frames = await self.backtest_service.load_frames(pair, limit=limit)
                    if summary is None:
                        readiness = SelectionDataReadiness().evaluate(
                            pair, frames, now_ms=now_ms,
                        )
                        if not readiness.eligible_for_walk_forward:
                            return AssetStrategyCandidate(
                                pair=pair,
                                scanner_rank=scanner_rank,
                                state="insufficient_data",
                                folds_evaluated=0,
                                folds_passed=0,
                                reasons=readiness.blocking_reasons or [readiness.status],
                            )
                    metadata = pair_metadata.get(pair)
                    fee = self.fallback_taker_fee_bps_per_side
                    fee_source = "configured_assumption"
                    quantity_step = Decimal("0.00000001")
                    if metadata is not None:
                        if metadata.taker_fee_rate_quote is not None:
                            fee = metadata.taker_fee_rate_quote * Decimal("10000")
                            fee_source = "bitbank_pair_metadata"
                        if metadata.unit_amount > 0:
                            quantity_step = metadata.unit_amount
                    candidate = await asyncio.to_thread(
                        self.selection_engine.evaluate_pair,
                        pair,
                        frames,
                        initial_capital_jpy=self.initial_capital_jpy,
                        taker_fee_bps_per_side=fee,
                        slippage_bps_per_side=self.slippage_bps_per_side,
                        spread_cost_buffer_bps=self.spread_cost_buffer_bps,
                        quantity_step=quantity_step,
                        fee_source=fee_source,
                    )
                    return candidate.model_copy(update={"scanner_rank": scanner_rank})
                except (LookupError, ValueError) as exc:
                    return AssetStrategyCandidate(
                        pair=pair, scanner_rank=scanner_rank,
                        state="insufficient_data", folds_evaluated=0,
                        folds_passed=0,
                        reasons=[f"historical_data_unavailable:{type(exc).__name__}"],
                    )

        candidates = await asyncio.gather(
            *(evaluate(pair, rank) for rank, pair in enumerate(pairs, start=1))
        )
        return self.selection_engine.select_market(
            candidates, generated_at_ms=int(time.time() * 1000),
            total_scanner_eligible_pairs=total_scanner_eligible_pairs,
        )
