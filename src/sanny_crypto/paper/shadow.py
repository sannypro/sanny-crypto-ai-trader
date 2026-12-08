"""Forward-only paper shadow outcomes for rejected or unselected entry candidates.

This tracker reads already-persisted closed 1-minute candles. It never submits orders,
reserves cash, mutates the paper portfolio, or participates in entry decisions.
"""
import logging
from decimal import Decimal, InvalidOperation


HORIZONS_MS = {
    "1h": 60 * 60 * 1000,
    "4h": 4 * 60 * 60 * 1000,
    "24h": 24 * 60 * 60 * 1000,
}
REFERENCE_NOTIONAL_JPY = Decimal("10000")
CANDLE_LOOKBACK_LIMIT = 1600
LOGGER = logging.getLogger(__name__)


class PaperShadowTradeTracker:
    """Resolve hypothetical long markouts after 1h, 4h and 24h using closed candles."""

    def __init__(
        self,
        *,
        paper_ledger_repository,
        market_data_repository,
        check_interval_ms: int = 60_000,
        max_pairs_per_check: int = 4,
    ) -> None:
        if check_interval_ms < 15_000:
            raise ValueError("Shadow outcome check interval must be at least 15 seconds.")
        if not 1 <= max_pairs_per_check <= 50:
            raise ValueError("Shadow tracker pair batch must be between one and 50.")
        self.paper_ledger_repository = paper_ledger_repository
        self.market_data_repository = market_data_repository
        self.check_interval_ms = check_interval_ms
        self.max_pairs_per_check = max_pairs_per_check
        self._last_check_at_ms = 0
        self._last_pair_cursor: str | None = None
        self.last_pairs_inspected: tuple[str, ...] = ()

    @staticmethod
    def _decimal(value, field: str) -> Decimal | None:
        try:
            result = Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError):
            return None
        if not result.is_finite():
            return None
        return result

    @classmethod
    def _closed_candles(cls, events, *, pair: str, generated_at_ms: int, now_ms: int):
        candles = []
        for event in events:
            if str(getattr(event, "pair", "")).lower() != pair:
                continue
            if str(getattr(event, "event_type", "")) != "candle":
                continue
            payload = getattr(event, "payload", None)
            if not isinstance(payload, dict):
                continue
            if payload.get("interval") not in {None, "1min"}:
                continue
            source = str(getattr(event, "source", ""))
            if payload.get("is_closed") is not True and source != "rest_historical":
                continue
            try:
                candle_open_ms = int(getattr(event, "event_timestamp_ms"))
            except (TypeError, ValueError):
                continue
            candle_close_ms = candle_open_ms + 60_000
            if candle_open_ms < generated_at_ms or candle_close_ms > now_ms:
                continue
            close_price = cls._decimal(payload.get("close"), "close")
            if close_price is None or close_price <= 0:
                continue
            candles.append((candle_close_ms, close_price))
        return sorted(candles, key=lambda item: item[0])

    async def process_pending(self, *, now_ms: int) -> int:
        """Resolve due horizons when a closed future candle is available.

        A horizon is marked only from a candle that opened after the candidate timestamp
        and closed at or after the target time. Missing candles remain pending; they are
        never replaced with a current, stale or pre-decision price.
        """
        now = int(now_ms)
        if self._last_check_at_ms and now - self._last_check_at_ms < self.check_interval_ms:
            return 0
        self._last_check_at_ms = now

        pending = await self.paper_ledger_repository.list_due_pending_shadow_trades(
            now_ms=now,
            retry_interval_ms=self.check_interval_ms,
            limit=250,
        )
        if not pending:
            return 0

        grouped: dict[str, list[dict]] = {}
        for row in pending:
            pair = str(row.get("pair", "")).strip().lower()
            if pair:
                grouped.setdefault(pair, []).append(row)

        pair_order = sorted(grouped)
        if not pair_order:
            self.last_pairs_inspected = ()
            return 0
        start_index = 0
        if self._last_pair_cursor is not None:
            start_index = next(
                (
                    index
                    for index, pair in enumerate(pair_order)
                    if pair > self._last_pair_cursor
                ),
                0,
            )
        rotated_pairs = pair_order[start_index:] + pair_order[:start_index]
        selected_pairs = rotated_pairs[:self.max_pairs_per_check]
        self._last_pair_cursor = selected_pairs[-1]
        self.last_pairs_inspected = tuple(selected_pairs)
        selected_rows = sum(len(grouped[pair]) for pair in selected_pairs)
        LOGGER.info(
            "Paper shadow tracker batch: pending_pairs=%d inspected_pairs=%d "
            "pending_rows=%d cursor=%s",
            len(pair_order),
            len(selected_pairs),
            selected_rows,
            self._last_pair_cursor,
        )

        changed_count = 0
        for pair in selected_pairs:
            rows = grouped[pair]
            events = await self.market_data_repository.list_candle_events(
                pair=pair,
                interval="1min",
                limit=CANDLE_LOOKBACK_LIMIT,
            )
            for row in rows:
                generated_at_ms = int(row["generated_at_ms"])
                entry_price = self._decimal(row.get("entry_price_jpy"), "entry_price")
                if entry_price is None or entry_price <= 0:
                    continue
                candles = self._closed_candles(
                    events,
                    pair=pair,
                    generated_at_ms=generated_at_ms,
                    now_ms=now,
                )
                fee_bps = self._decimal(row.get("fee_bps_per_side", 0), "fee") or Decimal("0")
                slippage_bps = (
                    self._decimal(row.get("slippage_bps_per_side", 0), "slippage")
                    or Decimal("0")
                )
                spread_bps = (
                    self._decimal(row.get("spread_cost_bps", 0), "spread")
                    or Decimal("0")
                )
                notional = (
                    self._decimal(row.get("reference_notional_jpy", REFERENCE_NOTIONAL_JPY), "notional")
                    or REFERENCE_NOTIONAL_JPY
                )
                total_cost_bps = fee_bps * 2 + slippage_bps * 2 + spread_bps
                results = dict(row.get("horizon_results_json") or {})
                modified = False

                for horizon, offset_ms in HORIZONS_MS.items():
                    current = dict(results.get(horizon) or {})
                    if current.get("status") == "resolved":
                        continue
                    target_at_ms = generated_at_ms + offset_ms
                    current.setdefault("target_at_ms", target_at_ms)
                    if now < target_at_ms:
                        results[horizon] = current
                        continue

                    last_checked_at_ms = current.get("last_checked_at_ms")
                    if last_checked_at_ms is not None:
                        try:
                            recently_checked = (
                                now - int(last_checked_at_ms) < self.check_interval_ms
                            )
                        except (TypeError, ValueError):
                            recently_checked = False
                        if recently_checked:
                            results[horizon] = current
                            continue

                    mark = next(
                        (item for item in candles if item[0] >= target_at_ms),
                        None,
                    )
                    if mark is None:
                        current["status"] = "pending"
                        current["data_status"] = "awaiting_closed_future_candle"
                        current["last_checked_at_ms"] = now
                        results[horizon] = current
                        modified = True
                        continue

                    mark_timestamp_ms, mark_price = mark
                    gross_return_bps = (
                        (mark_price - entry_price) / entry_price * Decimal("10000")
                    )
                    net_return_bps = gross_return_bps - total_cost_bps
                    estimated_pnl = notional * net_return_bps / Decimal("10000")
                    current.update({
                        "status": "resolved",
                        "data_status": "closed_future_candle",
                        "mark_timestamp_ms": mark_timestamp_ms,
                        "mark_price_jpy": str(mark_price),
                        "gross_return_bps": str(gross_return_bps.quantize(Decimal("0.01"))),
                        "estimated_cost_bps": str(total_cost_bps.quantize(Decimal("0.01"))),
                        "net_return_bps": str(net_return_bps.quantize(Decimal("0.01"))),
                        "reference_notional_jpy": str(notional),
                        "estimated_net_pnl_jpy": str(estimated_pnl.quantize(Decimal("0.01"))),
                        "outcome": (
                            "profitable" if net_return_bps > 0
                            else "loss" if net_return_bps < 0
                            else "breakeven"
                        ),
                    })
                    results[horizon] = current
                    modified = True

                if modified:
                    updated = await self.paper_ledger_repository.update_shadow_trade_horizons(
                        shadow_id=str(row["shadow_id"]),
                        horizon_results_json=results,
                        updated_at_ms=now,
                    )
                    if updated:
                        changed_count += 1
        LOGGER.info(
            "Paper shadow tracker batch finished: inspected_pairs=%d outcomes_updated=%d",
            len(selected_pairs),
            changed_count,
        )
        return changed_count
