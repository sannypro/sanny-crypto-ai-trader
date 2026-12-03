"""Market-wide walk-forward selection followed by a single risk-gated paper entry."""

import asyncio
from sanny_crypto.paper.models import PaperAutoEntryCycleResponse, PaperEntryRequest


class PaperAutoEntryService:
    """Select at most one eligible pair/strategy, then use the existing paper execution gate."""

    def __init__(
        self,
        *,
        catalog_client,
        market_client,
        scanner_engine,
        selection_service,
        paper_execution_service,
        max_pairs: int = 3,
        candle_limit: int = 12000,
        entry_interval_seconds: int = 3600,
        enabled: bool = True,
    ) -> None:
        if not 1 <= max_pairs <= 3:
            raise ValueError("Autonomous selector may evaluate between one and three pairs.")
        if not 9600 <= candle_limit <= 12000:
            raise ValueError("Autonomous selector candle limit must be between 9,600 and 12,000.")
        if entry_interval_seconds < 600:
            raise ValueError("Autonomous entry interval must be at least ten minutes.")
        self.catalog_client = catalog_client
        self.market_client = market_client
        self.scanner_engine = scanner_engine
        self.selection_service = selection_service
        self.paper_execution_service = paper_execution_service
        self.max_pairs = max_pairs
        self.candle_limit = candle_limit
        self.entry_interval_seconds = entry_interval_seconds
        self.enabled = enabled

    async def run_cycle(self, *, now_ms: int) -> PaperAutoEntryCycleResponse:
        if not self.enabled:
            return PaperAutoEntryCycleResponse(
                state="disabled",
                generated_at_ms=now_ms,
                rejection_reasons=["autonomous_paper_entry_disabled"],
            )
        pairs, statuses, tickers = await asyncio.gather(
            self.catalog_client.get_pairs(),
            self.catalog_client.get_statuses(),
            self.market_client.get_tickers(quote_currency="JPY"),
        )
        scan = self.scanner_engine.scan(
            pairs,
            statuses,
            tickers,
            quote_currency="JPY",
            limit=200,
            now_ms=now_ms,
        )
        eligible = [
            item for item in scan.candidates
            if item.state == "eligible"
        ][:self.max_pairs]
        if not eligible:
            return PaperAutoEntryCycleResponse(
                state="no_eligible_candidates",
                generated_at_ms=now_ms,
                scanner_eligible_pairs=scan.eligible_count,
                rejection_reasons=["scanner_returned_no_eligible_jpy_spot_pairs"],
            )

        pair_metadata = {item.name.lower(): item for item in pairs}
        selection = await self.selection_service.select(
            [item.pair for item in eligible],
            pair_metadata=pair_metadata,
            total_scanner_eligible_pairs=scan.eligible_count,
            limit=self.candle_limit,
        )
        selected_pair = selection.selected_pair
        selected_strategy = selection.selected_strategy
        selected_candidate = next(
            (
                candidate for candidate in selection.candidates
                if candidate.pair == selected_pair
                and candidate.state == "passed"
                and candidate.selected_strategy == selected_strategy
            ),
            None,
        )
        selection_is_approved = (
            selection.status == "selected"
            and selection.no_trade_recommendation is False
            and selected_pair is not None
            and selected_strategy is not None
            and selected_candidate is not None
        )
        if not selection_is_approved:
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
                scanner_eligible_pairs=scan.eligible_count,
                pairs_evaluated=selection.pairs_evaluated,
                selection_status=selection.status,
                rejection_reasons=["walk_forward_selector_recommended_no_trade_or_had_no_verified_candidate"],
            )

        interval_ms = self.entry_interval_seconds * 1000
        cycle_bucket = now_ms // interval_ms
        idempotency_key = (
            f"auto-entry:{selected_pair}:{selected_strategy}:{cycle_bucket}"
        )[:128]
        execution = await self.paper_execution_service.execute_entry(
            PaperEntryRequest(
                pair=selected_pair,
                strategy=selected_strategy,
                idempotency_key=idempotency_key,
            ),
            now_ms=now_ms,
        )
        if execution.state == "filled":
            state = "filled"
        elif execution.state == "already_processed":
            state = "already_processed"
        else:
            state = "blocked"
        return PaperAutoEntryCycleResponse(
            state=state,
            generated_at_ms=now_ms,
            scanner_eligible_pairs=scan.eligible_count,
            pairs_evaluated=selection.pairs_evaluated,
            selected_pair=selected_pair,
            selected_strategy=selected_strategy,
            selection_status=selection.status,
            paper_execution=execution,
            rejection_reasons=execution.rejection_reasons,
        )
