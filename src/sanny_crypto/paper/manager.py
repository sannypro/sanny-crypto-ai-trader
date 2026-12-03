"""Persistent rule-based paper position manager; no exchange order endpoint is used."""

import asyncio
import time
from decimal import Decimal, ROUND_DOWN

from sanny_crypto.paper.execution import PaperExecutionRejected, PaperExecutionSimulator
from sanny_crypto.paper.models import PaperManageAction, PaperManageResponse


ZERO = Decimal("0")
TEN_THOUSAND = Decimal("10000")


class PaperPositionManager:
    """Monitor stored stops/targets, ratchet trailing stops, and simulate reduce-only SELL exits."""

    def __init__(
        self,
        *,
        paper_ledger_repository,
        market_client,
        catalog_client,
        paper_execution_simulator: PaperExecutionSimulator,
        microstructure_engine,
        fallback_fee_bps_per_side: Decimal,
        minimum_order_notional_jpy: Decimal,
        maximum_ticker_age_seconds: int = 90,
        quote_currency: str = "JPY",
    ) -> None:
        self.paper_ledger_repository = paper_ledger_repository
        self.market_client = market_client
        self.catalog_client = catalog_client
        self.paper_execution_simulator = paper_execution_simulator
        self.microstructure_engine = microstructure_engine
        self.fallback_fee_bps_per_side = Decimal(fallback_fee_bps_per_side)
        self.minimum_order_notional_jpy = Decimal(minimum_order_notional_jpy)
        self.maximum_ticker_age_seconds = maximum_ticker_age_seconds
        self.quote_currency = quote_currency.strip().upper()
        self._management_lock = asyncio.Lock()

    @staticmethod
    def _partial_exit_quantity(
        *,
        quantity: Decimal,
        unit_amount: Decimal,
        minimum_amount: Decimal,
        mark_price: Decimal,
        minimum_notional_jpy: Decimal,
    ) -> Decimal:
        """Close half at first target, unless that would leave an untradeable dust remainder."""
        if unit_amount <= ZERO:
            return quantity
        partial = (quantity / Decimal("2") / unit_amount).to_integral_value(
            rounding=ROUND_DOWN
        ) * unit_amount
        remainder = quantity - partial
        if (
            partial < minimum_amount
            or remainder < minimum_amount
            or partial * mark_price < minimum_notional_jpy
        ):
            return quantity
        return partial

    async def manage_positions(self, *, now_ms: int | None = None) -> PaperManageResponse:
        async with self._management_lock:
            return await self._manage_positions_locked(now_ms=now_ms)

    async def _manage_positions_locked(self, *, now_ms: int | None = None) -> PaperManageResponse:
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        positions = await self.paper_ledger_repository.get_open_positions_for_management()
        if not positions:
            return PaperManageResponse(
                generated_at_ms=now,
                checked_positions=0,
                holding_count=0,
                exited_count=0,
                blocked_count=0,
                actions=[],
            )

        tickers, pair_rows, status_rows = await asyncio.gather(
            self.market_client.get_tickers(quote_currency=self.quote_currency),
            self.catalog_client.get_pairs(),
            self.catalog_client.get_statuses(),
        )
        ticker_by_pair = {item.pair.strip().lower(): item for item in tickers}
        pair_by_name = {item.name.strip().lower(): item for item in pair_rows}
        status_by_pair = {item.pair.strip().lower(): item for item in status_rows}
        actions: list[PaperManageAction] = []

        for position in positions:
            pair = position.pair.strip().lower()
            ticker = ticker_by_pair.get(pair)
            if ticker is None:
                actions.append(PaperManageAction(
                    pair=pair, state="blocked", reason="ticker_unavailable",
                    rejection_reasons=["current_position_mark_unavailable"],
                ))
                continue
            age_ms = now - ticker.timestamp
            if age_ms < 0 or age_ms > self.maximum_ticker_age_seconds * 1000:
                actions.append(PaperManageAction(
                    pair=pair, state="blocked", reason="ticker_stale_or_future_dated",
                    mark_price_jpy=ticker.last,
                    rejection_reasons=["current_position_mark_stale_or_future_dated"],
                ))
                continue
            if (
                not position.controls_active
                or position.stop_price_jpy is None
                or position.target_price_jpy is None
                or position.high_watermark_price_jpy is None
                or position.unit_amount <= ZERO
            ):
                actions.append(PaperManageAction(
                    pair=pair, state="blocked", reason="persisted_exit_controls_unavailable",
                    mark_price_jpy=ticker.last,
                    rejection_reasons=["position_has_no_active_persisted_exit_rules"],
                ))
                continue

            try:
                high_watermark = await self.paper_ledger_repository.update_position_high_watermark(
                    pair=pair,
                    high_watermark_price_jpy=ticker.last,
                    now_ms=now,
                )
            except (LookupError, ValueError) as exc:
                actions.append(PaperManageAction(
                    pair=pair, state="blocked", reason="position_control_update_failed",
                    mark_price_jpy=ticker.last,
                    rejection_reasons=[type(exc).__name__],
                ))
                continue

            trailing_stop = (
                high_watermark
                * (Decimal("1") - position.trailing_stop_bps / TEN_THOUSAND)
                if position.trailing_stop_bps > ZERO
                else ZERO
            )
            effective_stop = max(position.stop_price_jpy, trailing_stop)
            mark = ticker.last
            exit_reason = None
            is_target_partial = False
            if mark <= effective_stop:
                exit_reason = (
                    "trailing_stop"
                    if trailing_stop > position.stop_price_jpy
                    else "stop_loss"
                )
            elif mark >= position.target_price_jpy and not position.target_triggered:
                exit_reason = "take_profit"
                is_target_partial = True

            if exit_reason is None:
                actions.append(PaperManageAction(
                    pair=pair,
                    state="holding",
                    reason="no_exit_level_triggered",
                    mark_price_jpy=mark,
                    effective_stop_price_jpy=effective_stop,
                    remaining_quantity=position.quantity,
                ))
                continue

            pair_info = pair_by_name.get(pair)
            pair_status = status_by_pair.get(pair)
            if pair_info is None or pair_status is None:
                actions.append(PaperManageAction(
                    pair=pair, state="blocked", reason=exit_reason,
                    mark_price_jpy=mark, effective_stop_price_jpy=effective_stop,
                    rejection_reasons=["pair_metadata_or_exchange_status_unavailable"],
                ))
                continue
            if (
                not pair_info.is_enabled
                or pair_info.stop_order
                or pair_info.stop_order_and_cancel
                or pair_info.stop_sell_order
                or pair_status.status != "NORMAL"
            ):
                actions.append(PaperManageAction(
                    pair=pair, state="blocked", reason=exit_reason,
                    mark_price_jpy=mark, effective_stop_price_jpy=effective_stop,
                    rejection_reasons=["exchange_pair_does_not_allow_normal_exit"],
                ))
                continue

            exit_quantity = position.quantity
            if is_target_partial:
                exit_quantity = self._partial_exit_quantity(
                    quantity=position.quantity,
                    unit_amount=position.unit_amount,
                    minimum_amount=position.minimum_amount,
                    mark_price=mark,
                    minimum_notional_jpy=self.minimum_order_notional_jpy,
                )

            try:
                order_book = await self.market_client.get_depth(pair)
                requested_notional = exit_quantity * mark
                microstructure = self.microstructure_engine.analyze(
                    order_book,
                    requested_notional_jpy=requested_notional,
                    reference_mid_price=mark,
                    now_ms=now,
                )
                if microstructure.state != "ready":
                    raise PaperExecutionRejected(
                        "Exit order book is not ready: " + ",".join(microstructure.state_flags)
                    )
                fee_bps = self.fallback_fee_bps_per_side
                if pair_info.taker_fee_rate_quote is not None:
                    fee_bps = pair_info.taker_fee_rate_quote * TEN_THOUSAND
                execution = self.paper_execution_simulator.simulate(
                    order_book,
                    pair=pair,
                    side="sell",
                    quantity=exit_quantity,
                    fee_bps_per_side=fee_bps,
                    now_ms=now,
                )
            except (PaperExecutionRejected, ValueError) as exc:
                actions.append(PaperManageAction(
                    pair=pair, state="blocked", reason=exit_reason,
                    mark_price_jpy=mark, effective_stop_price_jpy=effective_stop,
                    exit_quantity=exit_quantity, remaining_quantity=position.quantity,
                    rejection_reasons=[f"paper_exit_simulation_rejected:{type(exc).__name__}:{exc}"],
                ))
                continue

            idempotency_key = (
                f"paper-exit:{pair}:{exit_reason}:"
                f"{order_book.timestamp}:{position.updated_at_ms}"
            )[:128]
            control_updates = {
                "high_watermark_price_jpy": high_watermark,
            }
            if is_target_partial and exit_quantity < position.quantity:
                control_updates["target_triggered"] = True
            metadata = {
                "exit_reason": exit_reason,
                "mark_price_jpy": str(mark),
                "effective_stop_price_jpy": str(effective_stop),
                "target_price_jpy": str(position.target_price_jpy),
                "stop_price_jpy": str(position.stop_price_jpy),
                "high_watermark_price_jpy": str(high_watermark),
                "paper_execution": execution.model_dump(mode="json"),
                "trigger_ticker_timestamp_ms": ticker.timestamp,
                "exit_order_book_timestamp_ms": order_book.timestamp,
                "target_partial_exit": bool(is_target_partial and exit_quantity < position.quantity),
            }
            try:
                order, created = await self.paper_ledger_repository.record_fill(
                    pair=pair,
                    side="sell",
                    quantity=execution.quantity,
                    price=execution.average_fill_price,
                    fee_jpy=execution.estimated_fee_jpy,
                    idempotency_key=idempotency_key,
                    now_ms=now,
                    metadata_json=metadata,
                    control_updates=control_updates,
                )
            except ValueError as exc:
                actions.append(PaperManageAction(
                    pair=pair, state="blocked", reason=exit_reason,
                    mark_price_jpy=mark, effective_stop_price_jpy=effective_stop,
                    exit_quantity=exit_quantity, remaining_quantity=position.quantity,
                    rejection_reasons=[f"paper_exit_ledger_rejected:{type(exc).__name__}"],
                ))
                continue

            remaining = max(ZERO, position.quantity - execution.quantity)
            if not created:
                state = "blocked"
                action_reason = "exit_already_processed"
            elif remaining == ZERO:
                state = "closed"
                action_reason = exit_reason
            else:
                state = "partial_exit"
                action_reason = "take_profit_partial"
            actions.append(PaperManageAction(
                pair=pair,
                state=state,
                reason=action_reason,
                mark_price_jpy=mark,
                effective_stop_price_jpy=effective_stop,
                exit_quantity=execution.quantity,
                remaining_quantity=remaining,
                order=order,
                execution=execution,
                rejection_reasons=[] if created else ["duplicate_exit_idempotency_key"],
            ))

        return PaperManageResponse(
            generated_at_ms=now,
            checked_positions=len(positions),
            holding_count=sum(item.state == "holding" for item in actions),
            exited_count=sum(item.state in {"partial_exit", "closed"} for item in actions),
            blocked_count=sum(item.state == "blocked" for item in actions),
            actions=actions,
        )
