from types import SimpleNamespace

import pytest

from sanny_crypto.paper.autonomy import PaperAutoEntryService
from sanny_crypto.paper.models import PaperExecutionOutcome

NOW = 1_800_000_000_000


class FakeCatalog:
    async def get_pairs(self):
        return [SimpleNamespace(name="btc_jpy")]

    async def get_statuses(self):
        return [SimpleNamespace(pair="btc_jpy")]


class FakeMarket:
    async def get_tickers(self, quote_currency=None):
        return [SimpleNamespace(pair="btc_jpy")]


class FakeScanner:
    def __init__(self, eligible=True):
        self.eligible = eligible
        self.calls = 0

    def scan(self, *args, **kwargs):
        self.calls += 1
        candidates = (
            [SimpleNamespace(pair="btc_jpy", state="eligible")]
            if self.eligible else []
        )
        return SimpleNamespace(candidates=candidates, eligible_count=len(candidates))


class FakeSelectionService:
    def __init__(self, *, approved):
        self.approved = approved
        self.calls = 0

    async def select(self, pairs, **kwargs):
        self.calls += 1
        if not self.approved:
            return SimpleNamespace(
                status="no_strategy_passed",
                no_trade_recommendation=True,
                selected_pair=None,
                selected_strategy=None,
                candidates=[],
                pairs_evaluated=len(pairs),
            )
        return SimpleNamespace(
            status="selected",
            no_trade_recommendation=False,
            selected_pair="btc_jpy",
            selected_strategy="trend_pullback",
            candidates=[
                SimpleNamespace(
                    pair="btc_jpy",
                    state="passed",
                    selected_strategy="trend_pullback",
                )
            ],
            pairs_evaluated=len(pairs),
        )


class FakePaperExecutionService:
    def __init__(self, state="filled"):
        self.state = state
        self.requests = []

    async def execute_entry(self, request, *, now_ms):
        self.requests.append((request, now_ms))
        return PaperExecutionOutcome(
            state=self.state,
            pair=request.pair.lower(),
            strategy=request.strategy,
            generated_at_ms=now_ms,
            rejection_reasons=[] if self.state != "blocked" else ["portfolio_risk_blocked"],
        )


def make_service(*, eligible=True, approved=True, execution_state="filled"):
    scanner = FakeScanner(eligible=eligible)
    selection = FakeSelectionService(approved=approved)
    execution = FakePaperExecutionService(state=execution_state)
    service = PaperAutoEntryService(
        catalog_client=FakeCatalog(),
        market_client=FakeMarket(),
        scanner_engine=scanner,
        selection_service=selection,
        paper_execution_service=execution,
        max_pairs=3,
        candle_limit=12000,
        entry_interval_seconds=3600,
        enabled=True,
    )
    return service, scanner, selection, execution


@pytest.mark.asyncio
async def test_auto_entry_runs_only_after_walk_forward_explicitly_selects_a_passed_candidate():
    service, scanner, selection, execution = make_service()
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assert result.selected_pair == "btc_jpy"
    assert result.selected_strategy == "trend_pullback"
    assert scanner.calls == 1
    assert selection.calls == 1
    assert len(execution.requests) == 1
    request, used_now = execution.requests[0]
    assert request.pair == "btc_jpy"
    assert request.strategy == "trend_pullback"
    assert request.idempotency_key == f"auto-entry:btc_jpy:trend_pullback:{NOW // 3_600_000}"
    assert used_now == NOW


@pytest.mark.asyncio
async def test_auto_entry_fails_closed_when_walk_forward_recommends_no_trade():
    service, scanner, selection, execution = make_service(approved=False)
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert result.rejection_reasons
    assert scanner.calls == 1
    assert selection.calls == 1
    assert execution.requests == []


@pytest.mark.asyncio
async def test_auto_entry_does_not_run_selection_when_scanner_has_no_eligible_pairs():
    service, scanner, selection, execution = make_service(eligible=False)
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_eligible_candidates"
    assert selection.calls == 0
    assert execution.requests == []


@pytest.mark.asyncio
async def test_auto_entry_preserves_portfolio_risk_block_result():
    service, scanner, selection, execution = make_service(execution_state="blocked")
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "blocked"
    assert result.rejection_reasons == ["portfolio_risk_blocked"]
    assert len(execution.requests) == 1


def test_auto_entry_rejects_too_frequent_selector_cycles():
    with pytest.raises(ValueError, match="ten minutes"):
        PaperAutoEntryService(
            catalog_client=FakeCatalog(),
            market_client=FakeMarket(),
            scanner_engine=FakeScanner(),
            selection_service=FakeSelectionService(approved=True),
            paper_execution_service=FakePaperExecutionService(),
            entry_interval_seconds=60,
        )
