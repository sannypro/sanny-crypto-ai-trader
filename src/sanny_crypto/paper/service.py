"""Risk-gated strategy-to-paper-ledger entry orchestration; no exchange order API is used."""

import asyncio
import time
from decimal import Decimal

from sanny_crypto.backtest.engine import INTERVAL_MS
from sanny_crypto.exchange.bitbank.client import normalize_pair
from sanny_crypto.paper.execution import PaperExecutionRejected, PaperExecutionSimulator
from sanny_crypto.paper.models import (
    PaperEntryRequest,
    PaperExecutionOutcome,
)
from sanny_crypto.risk.models import RiskEvaluationRequest
from sanny_crypto.strategy.models import StrategyResearchResponse


class PaperExecutionService:
    """Create one paper BUY only after fresh data, strategy, book and portfolio-risk gates pass."""

    def __init__(
        self,
        *,
        strategy_research_service,
        paper_ledger_repository,
        paper_execution_simulator: PaperExecutionSimulator,
        portfolio_risk_engine,
        microstructure_engine,
        market_client,
        catalog_client,
        fallback_fee_bps_per_side: Decimal,
        minimum_order_notional_jpy: Decimal,
        maximum_ticker_age_seconds: int = 90,
        quote_currency: str = "JPY",
        timezone_name: str = "Asia/Tokyo",
        trailing_stop_bps: Decimal = Decimal("100"),
    ) -> None:
        self.strategy_research_service = strategy_research_service
        self.paper_ledger_repository = paper_ledger_repository
        self.paper_execution_simulator = paper_execution_simulator
        self.portfolio_risk_engine = portfolio_risk_engine
        self.microstructure_engine = microstructure_engine
        self.market_client = market_client
        self.catalog_client = catalog_client
        self.fallback_fee_bps_per_side = Decimal(fallback_fee_bps_per_side)
        self.minimum_order_notional_jpy = Decimal(minimum_order_notional_jpy)
        self.maximum_ticker_age_seconds = maximum_ticker_age_seconds
        self.quote_currency = quote_currency.strip().upper()
        self.timezone_name = timezone_name
        self.trailing_stop_bps = Decimal(trailing_stop_bps)
        if self.trailing_stop_bps < 0:
            raise ValueError("Trailing stop distance cannot be negative.")
        self._execution_lock = asyncio.Lock()

    @staticmethod
    def _blocked(
        *,
        pair: str,
        strategy: str,
        now_ms: int,
        reasons: list[str],
        risk_evaluation=None,
    ) -> PaperExecutionOutcome:
        return PaperExecutionOutcome(
            state="blocked",
            pair=pair,
            strategy=strategy,
            generated_at_ms=now_ms,
            risk_evaluation=risk_evaluation,
            rejection_reasons=sorted(set(reasons)),
        )

    @staticmethod
    def _latest_candles_are_fresh(
        research: StrategyResearchResponse,
        *,
        now_ms: int,
    ) -> bool:
        summaries = {item.interval: item for item in research.timeframes}
        for interval in ("1min", "5min", "15min"):
            summary = summaries.get(interval)
            if summary is None or summary.latest_closed_candle_timestamp_ms is None:
                return False
            close_ms = summary.latest_closed_candle_timestamp_ms + INTERVAL_MS[interval]
            age_ms = now_ms - close_ms
            if age_ms < 0 or age_ms > INTERVAL_MS[interval] * 3:
                return False
        return True

    async def execute_entry(
        self,
        request: PaperEntryRequest,
        *,
        now_ms: int | None = None,
    ) -> PaperExecutionOutcome:
        """Serialize same-process portfolio checks and writes to prevent snapshot races."""
        async with self._execution_lock:
            return await self._execute_entry_locked(request, now_ms=now_ms)

    async def _execute_entry_locked(
        self,
        request: PaperEntryRequest,
        *,
        now_ms: int | None = None,
    ) -> PaperExecutionOutcome:
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        try:
            pair = normalize_pair(request.pair)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        strategy = request.strategy

        existing = await self.paper_ledger_repository.get_order_by_idempotency_key(
            request.idempotency_key
        )
        if existing is not None:
            if (
                existing.pair == pair
                and existing.side == "buy"
                and existing.metadata.get("strategy") == strategy
            ):
                return PaperExecutionOutcome(
                    state="already_processed",
                    pair=pair,
                    strategy=strategy,
                    generated_at_ms=now,
                    order=existing,
                    rejection_reasons=[],
                )
            raise ValueError("Idempotency key is already used by a different paper-entry request.")

        pair_rows, status_rows = await asyncio.gather(
            self.catalog_client.get_pairs(),
            self.catalog_client.get_statuses(),
        )
        pair_info = next((item for item in pair_rows if item.name.lower() == pair), None)
        pair_status = next((item for item in status_rows if item.pair.lower() == pair), None)
        if pair_info is None or pair_status is None:
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=["pair_metadata_or_exchange_status_unavailable"],
            )

        fee_bps = self.fallback_fee_bps_per_side
        fee_source = "configured_assumption"
        if pair_info.taker_fee_rate_quote is not None:
            fee_bps = pair_info.taker_fee_rate_quote * Decimal("10000")
            fee_source = "bitbank_pair_metadata"

        research_task = self.strategy_research_service.research(
            pair,
            limit=200,
            fee_bps_per_side=fee_bps,
            fee_source=fee_source,
            now_ms=now,
        )
        tickers_task = self.market_client.get_tickers(quote_currency=self.quote_currency)
        depth_task = self.market_client.get_depth(pair)
        portfolio_task = self.paper_ledger_repository.get_portfolio_snapshot(limit=1)
        research, tickers, order_book, portfolio_view = await asyncio.gather(
            research_task, tickers_task, depth_task, portfolio_task,
        )

        ticker_by_pair = {ticker.pair.lower(): ticker for ticker in tickers}
        entry_ticker = ticker_by_pair.get(pair)
        if entry_ticker is None:
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=["current_ticker_unavailable"],
            )
        ticker_age = now - entry_ticker.timestamp
        if ticker_age < 0 or ticker_age > self.maximum_ticker_age_seconds * 1000:
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=["current_ticker_stale_or_future_dated"],
            )

        mark_prices: dict[str, Decimal] = {pair: entry_ticker.last}
        for position in portfolio_view.open_positions:
            ticker = ticker_by_pair.get(position.pair)
            if ticker is None:
                return self._blocked(
                    pair=pair, strategy=strategy, now_ms=now,
                    reasons=[f"missing_open_position_mark:{position.pair}"],
                )
            age_ms = now - ticker.timestamp
            if age_ms < 0 or age_ms > self.maximum_ticker_age_seconds * 1000:
                return self._blocked(
                    pair=pair, strategy=strategy, now_ms=now,
                    reasons=[f"stale_open_position_mark:{position.pair}"],
                )
            mark_prices[position.pair] = ticker.last

        if research.news_guard.state != "clear":
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=[f"news_guard_{research.news_guard.state}", *research.news_guard.flags],
            )
        if not self._latest_candles_are_fresh(research, now_ms=now):
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=["strategy_timeframe_data_missing_stale_or_future_dated"],
            )
        candidate = next((item for item in research.candidates if item.strategy == strategy), None)
        if candidate is None:
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=["requested_strategy_candidate_unavailable"],
            )
        if candidate.state != "research_candidate":
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=candidate.rejection_reasons or ["strategy_candidate_not_approved"],
            )
        if (
            candidate.stop_reference_price is None
            or candidate.target_reference_price is None
            or candidate.stop_reference_price <= 0
            or candidate.target_reference_price <= 0
        ):
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=["strategy_stop_or_target_unavailable"],
            )

        microstructure = self.microstructure_engine.analyze(
            order_book,
            requested_notional_jpy=self.minimum_order_notional_jpy,
            reference_mid_price=entry_ticker.last,
            now_ms=now,
        )
        if microstructure.state != "ready":
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=[f"order_book_{microstructure.state}", *microstructure.state_flags],
            )
        if microstructure.spread_bps is None or microstructure.best_ask is None:
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=["order_book_spread_or_best_ask_unavailable"],
            )

        try:
            risk_portfolio = await self.paper_ledger_repository.get_risk_snapshot(
                mark_prices_jpy=mark_prices,
                now_ms=now,
                timezone_name=self.timezone_name,
            )
        except (LookupError, ValueError) as exc:
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=[f"paper_portfolio_risk_snapshot_unavailable:{type(exc).__name__}"],
            )

        def make_risk_request(entry_price: Decimal, slippage_bps: Decimal) -> RiskEvaluationRequest:
            return RiskEvaluationRequest(
                pair=pair,
                entry_price=entry_price,
                stop_price=candidate.stop_reference_price,
                target_price=candidate.target_reference_price,
                portfolio=risk_portfolio,
                strategy_candidate_approved=True,
                market_data_fresh=True,
                news_guard_clear=True,
                order_book_state="ready",
                estimated_slippage_bps_per_side=slippage_bps,
                spread_cost_buffer_bps=microstructure.spread_bps,
            )

        initial_risk = self.portfolio_risk_engine.evaluate(
            make_risk_request(
                microstructure.best_ask,
                self.paper_execution_simulator.maximum_slippage_bps,
            ),
            pair_info=pair_info,
            pair_status=pair_status,
            now_ms=now,
        )
        if initial_risk.state != "approved":
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=initial_risk.rejection_reasons,
                risk_evaluation=initial_risk,
            )

        quantity = initial_risk.approved_quantity
        execution = None
        final_risk = None
        try:
            for _ in range(3):
                execution = self.paper_execution_simulator.simulate(
                    order_book,
                    pair=pair,
                    side="buy",
                    quantity=quantity,
                    fee_bps_per_side=fee_bps,
                    now_ms=now,
                )
                final_risk = self.portfolio_risk_engine.evaluate(
                    make_risk_request(
                        execution.average_fill_price,
                        execution.slippage_bps,
                    ),
                    pair_info=pair_info,
                    pair_status=pair_status,
                    now_ms=now,
                )
                if final_risk.state != "approved":
                    return self._blocked(
                        pair=pair, strategy=strategy, now_ms=now,
                        reasons=final_risk.rejection_reasons,
                        risk_evaluation=final_risk,
                    )
                if final_risk.approved_quantity >= quantity:
                    break
                quantity = final_risk.approved_quantity
            else:
                return self._blocked(
                    pair=pair, strategy=strategy, now_ms=now,
                    reasons=["risk_sizing_did_not_converge_after_fill_reprice"],
                    risk_evaluation=final_risk,
                )
        except PaperExecutionRejected as exc:
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=[f"paper_fill_rejected:{str(exc)}"],
            )

        if execution is None or final_risk is None:
            return self._blocked(
                pair=pair, strategy=strategy, now_ms=now,
                reasons=["paper_execution_did_not_produce_a_fill"],
            )

        metadata = {
            "strategy": strategy,
            "risk_evaluation": final_risk.model_dump(mode="json"),
            "paper_execution": execution.model_dump(mode="json"),
            "strategy_research_generated_at_ms": research.generated_at_ms,
            "news_guard": research.news_guard.model_dump(mode="json"),
            "ticker_timestamp_ms": entry_ticker.timestamp,
            "order_book_timestamp_ms": order_book.timestamp,
            "entry_stop_reference_price": str(candidate.stop_reference_price),
            "entry_target_reference_price": str(candidate.target_reference_price),
            "risk_session_timezone": self.timezone_name,
            "trailing_stop_bps": str(self.trailing_stop_bps),
        }
        order, created = await self.paper_ledger_repository.record_fill(
            pair=pair,
            side="buy",
            quantity=execution.quantity,
            price=execution.average_fill_price,
            fee_jpy=execution.estimated_fee_jpy,
            idempotency_key=request.idempotency_key,
            now_ms=now,
            metadata_json=metadata,
            position_rules={
                "stop_price_jpy": candidate.stop_reference_price,
                "target_price_jpy": candidate.target_reference_price,
                "trailing_stop_bps": self.trailing_stop_bps,
                "high_watermark_price_jpy": execution.average_fill_price,
                "unit_amount": pair_info.unit_amount,
                "minimum_amount": pair_status.min_amount,
            },
        )
        return PaperExecutionOutcome(
            state="filled" if created else "already_processed",
            pair=pair,
            strategy=strategy,
            generated_at_ms=now,
            order=order,
            execution=execution,
            risk_evaluation=final_risk,
            rejection_reasons=[],
        )
