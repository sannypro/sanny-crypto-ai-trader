import asyncio
from decimal import Decimal

import pytest

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus
from sanny_crypto.exchange.bitbank.models import OrderBook, OrderBookLevel, Ticker
from sanny_crypto.microstructure.engine import OrderBookMicrostructureEngine
from sanny_crypto.paper.execution import PaperExecutionSimulator
from sanny_crypto.paper.models import PaperEntryRequest
from sanny_crypto.paper.service import PaperExecutionService
from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository
from sanny_crypto.risk.engine import PortfolioRiskEngine
from sanny_crypto.strategy.models import (
    NewsGuardSummary,
    StrategyCandidate,
    StrategyResearchResponse,
    TimeframeSummary,
)

NOW = 1_800_000_000_000


def market_ticker(*, timestamp=NOW, last="10000000", pair="btc_jpy"):
    return Ticker(
        pair=pair,
        sell=Decimal("10001000"),
        buy=Decimal("9999000"),
        high=Decimal("10100000"),
        low=Decimal("9900000"),
        open=Decimal("9950000"),
        last=Decimal(last),
        vol=Decimal("100"),
        timestamp=timestamp,
    )


def order_book(*, timestamp=NOW):
    return OrderBook(
        pair="btc_jpy",
        asks=[
            OrderBookLevel(price=Decimal("10001000"), amount=Decimal("0.02")),
            OrderBookLevel(price=Decimal("10002000"), amount=Decimal("0.02")),
        ],
        bids=[
            OrderBookLevel(price=Decimal("9999000"), amount=Decimal("0.02")),
            OrderBookLevel(price=Decimal("9998000"), amount=Decimal("0.02")),
        ],
        timestamp=timestamp,
        sequence_id="paper-test-sequence",
    )


def pair_info():
    return BitbankPairInfo(
        name="btc_jpy",
        base_asset="btc",
        quote_asset="jpy",
        maker_fee_rate_quote=Decimal("0.0012"),
        taker_fee_rate_quote=Decimal("0.0012"),
        unit_amount=Decimal("0.0001"),
        is_enabled=True,
        stop_order=False,
        stop_order_and_cancel=False,
        stop_buy_order=False,
        stop_sell_order=False,
    )


def pair_status():
    return BitbankPairStatus(pair="btc_jpy", status="NORMAL", min_amount=Decimal("0.0001"))


def research(*, news_state="clear", ticker_timeframe_timestamp=None):
    durations = {"1min": 60_000, "5min": 300_000, "15min": 900_000}
    timeframes = [
        TimeframeSummary(
            interval=interval,
            candle_count=200,
            latest_closed_candle_timestamp_ms=(
                ticker_timeframe_timestamp
                if ticker_timeframe_timestamp is not None
                else NOW - duration
            ),
            market_regime="bullish",
            volatility_regime="normal",
            atr_14=Decimal("50000"),
        )
        for interval, duration in durations.items()
    ]
    candidate = StrategyCandidate(
        strategy="trend_pullback",
        state="research_candidate",
        entry_reference_price=Decimal("10000000"),
        stop_reference_price=Decimal("9950000"),
        target_reference_price=Decimal("10080000"),
        stop_risk_bps=Decimal("50"),
        gross_target_move_bps=Decimal("80"),
        assumed_taker_fee_bps_per_side=Decimal("12"),
        estimated_slippage_buffer_bps_per_side=Decimal("5"),
        spread_cost_buffer_bps=Decimal("2"),
        estimated_round_trip_cost_bps=Decimal("36"),
        net_target_headroom_bps=Decimal("44"),
        gross_reward_risk_ratio=Decimal("1.6"),
        rejection_reasons=[],
        missing_execution_checks=[],
        explanation="Test-approved deterministic paper research candidate.",
    )
    return StrategyResearchResponse(
        pair="btc_jpy",
        generated_at_ms=NOW,
        timeframes=timeframes,
        news_guard=NewsGuardSummary(
            state=news_state,
            checked_articles=10,
            high_impact_articles=1 if news_state == "high_impact_event" else 0,
            flags=["test"],
        ),
        fee_source="bitbank_pair_metadata",
        candidates=[candidate],
    )


class FakeStrategyResearchService:
    def __init__(self, response=None):
        self.response = response or research()
        self.calls = 0

    async def research(self, pair, **kwargs):
        self.calls += 1
        return self.response.model_copy(update={"pair": pair})


class FakeCatalog:
    async def get_pairs(self):
        return [pair_info()]

    async def get_statuses(self):
        return [pair_status()]


class FakeMarketClient:
    def __init__(self, *, ticker=None, book=None):
        self.ticker = ticker or market_ticker()
        self.book = book or order_book()

    async def get_tickers(self, quote_currency=None):
        return [self.ticker]

    async def get_depth(self, pair):
        return self.book


def make_service(repository, *, strategy=None, risk=None, market=None):
    return PaperExecutionService(
        strategy_research_service=strategy or FakeStrategyResearchService(),
        paper_ledger_repository=repository,
        paper_execution_simulator=PaperExecutionSimulator(
            maximum_book_age_seconds=15,
            maximum_slippage_bps=Decimal("40"),
        ),
        portfolio_risk_engine=risk or PortfolioRiskEngine(),
        microstructure_engine=OrderBookMicrostructureEngine(
            maximum_book_age_seconds=15,
            maximum_slippage_bps=Decimal("40"),
            maximum_ticker_dislocation_bps=Decimal("50"),
        ),
        market_client=market or FakeMarketClient(),
        catalog_client=FakeCatalog(),
        fallback_fee_bps_per_side=Decimal("12"),
        minimum_order_notional_jpy=Decimal("1000"),
        maximum_ticker_age_seconds=90,
        quote_currency="JPY",
        timezone_name="Asia/Tokyo",
    )


async def initialized_ledger(initial_cash="100000"):
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    await repository.initialize(
        initial_cash_jpy=Decimal(initial_cash),
        quote_currency="JPY",
        now_ms=NOW,
    )
    return repository


@pytest.mark.asyncio
async def test_paper_entry_requires_all_gates_then_records_one_simulated_fill():
    repository = await initialized_ledger()
    try:
        strategy = FakeStrategyResearchService()
        service = make_service(repository, strategy=strategy)
        result = await service.execute_entry(
            PaperEntryRequest(
                pair="BTC_JPY",
                strategy="trend_pullback",
                idempotency_key="entry-btc-0001",
            ),
            now_ms=NOW,
        )

        snapshot = await repository.get_portfolio_snapshot()
        assert result.state == "filled"
        assert result.order is not None
        assert result.order.side == "buy"
        assert result.execution is not None
        assert result.execution.quantity > 0
        assert result.risk_evaluation is not None
        assert result.risk_evaluation.state == "approved"
        assert snapshot.account.cash_balance_jpy < Decimal("100000")
        assert len(snapshot.open_positions) == 1
        assert snapshot.open_positions[0].pair == "btc_jpy"
        assert snapshot.open_positions[0].controls_active is True
        assert snapshot.open_positions[0].stop_price_jpy == Decimal("9950000")
        assert snapshot.open_positions[0].target_price_jpy == Decimal("10080000")
        assert snapshot.open_positions[0].trailing_stop_bps == Decimal("100")
        assert snapshot.open_positions[0].high_watermark_price_jpy == result.execution.average_fill_price
        assert snapshot.open_positions[0].unit_amount == Decimal("0.0001")
        assert len(snapshot.recent_orders) == 1
        assert strategy.calls == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_entry_is_idempotent_and_returns_existing_order_without_repricing():
    repository = await initialized_ledger()
    try:
        strategy = FakeStrategyResearchService()
        service = make_service(repository, strategy=strategy)
        request = PaperEntryRequest(
            pair="btc_jpy",
            strategy="trend_pullback",
            idempotency_key="entry-btc-0002",
        )
        first = await service.execute_entry(request, now_ms=NOW)
        second = await service.execute_entry(request, now_ms=NOW + 1000)
        snapshot = await repository.get_portfolio_snapshot()

        assert first.state == "filled"
        assert second.state == "already_processed"
        assert second.order.order_id == first.order.order_id
        assert len(snapshot.recent_orders) == 1
        assert strategy.calls == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_entry_blocks_when_news_guard_is_not_clear_without_writing_ledger():
    repository = await initialized_ledger()
    try:
        service = make_service(
            repository,
            strategy=FakeStrategyResearchService(research(news_state="high_impact_event")),
        )
        result = await service.execute_entry(
            PaperEntryRequest(
                pair="btc_jpy",
                strategy="trend_pullback",
                idempotency_key="entry-news-0001",
            ),
            now_ms=NOW,
        )
        snapshot = await repository.get_portfolio_snapshot()
        assert result.state == "blocked"
        assert "news_guard_high_impact_event" in result.rejection_reasons
        assert snapshot.account.cash_balance_jpy == Decimal("100000")
        assert snapshot.recent_orders == []
        assert snapshot.open_positions == []
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_entry_blocks_when_portfolio_kill_switch_is_enabled():
    repository = await initialized_ledger()
    try:
        service = make_service(
            repository,
            risk=PortfolioRiskEngine(kill_switch_enabled=True),
        )
        result = await service.execute_entry(
            PaperEntryRequest(
                pair="btc_jpy",
                strategy="trend_pullback",
                idempotency_key="entry-kill-0001",
            ),
            now_ms=NOW,
        )
        snapshot = await repository.get_portfolio_snapshot()
        assert result.state == "blocked"
        assert "emergency_kill_switch_enabled" in result.rejection_reasons
        assert snapshot.recent_orders == []
        assert snapshot.open_positions == []
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_entry_blocks_stale_ticker_and_stale_order_book():
    repository = await initialized_ledger()
    try:
        stale_ticker_service = make_service(
            repository,
            market=FakeMarketClient(ticker=market_ticker(timestamp=NOW - 100_000)),
        )
        stale_ticker_result = await stale_ticker_service.execute_entry(
            PaperEntryRequest(
                pair="btc_jpy",
                strategy="trend_pullback",
                idempotency_key="entry-stale-ticker",
            ),
            now_ms=NOW,
        )
        stale_book_service = make_service(
            repository,
            market=FakeMarketClient(book=order_book(timestamp=NOW - 30_000)),
        )
        stale_book_result = await stale_book_service.execute_entry(
            PaperEntryRequest(
                pair="btc_jpy",
                strategy="trend_pullback",
                idempotency_key="entry-stale-book",
            ),
            now_ms=NOW,
        )
        snapshot = await repository.get_portfolio_snapshot()

        assert stale_ticker_result.state == "blocked"
        assert "current_ticker_stale_or_future_dated" in stale_ticker_result.rejection_reasons
        assert stale_book_result.state == "blocked"
        assert "order_book_rejected" in stale_book_result.rejection_reasons
        assert snapshot.recent_orders == []
        assert snapshot.account.cash_balance_jpy == Decimal("100000")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_entry_blocks_when_open_position_has_no_fresh_mark_price():
    repository = await initialized_ledger()
    try:
        await repository.record_fill(
            pair="eth_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("10"),
            idempotency_key="seed-open-position",
            now_ms=NOW - 10,
        )
        service = make_service(repository)
        result = await service.execute_entry(
            PaperEntryRequest(
                pair="btc_jpy",
                strategy="trend_pullback",
                idempotency_key="entry-missing-mark",
            ),
            now_ms=NOW,
        )
        snapshot = await repository.get_portfolio_snapshot()
        assert result.state == "blocked"
        assert "missing_open_position_mark:eth_jpy" in result.rejection_reasons
        assert len(snapshot.recent_orders) == 1
        assert snapshot.account.cash_balance_jpy == Decimal("89990")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_entry_rejects_conflicting_idempotency_key_reuse():
    repository = await initialized_ledger()
    try:
        service = make_service(repository)
        request = PaperEntryRequest(
            pair="btc_jpy",
            strategy="trend_pullback",
            idempotency_key="entry-conflict-key",
        )
        first = await service.execute_entry(request, now_ms=NOW)
        conflicting = request.model_copy(update={"strategy": "confirmed_breakout"})
        with pytest.raises(ValueError, match="different paper-entry request"):
            await service.execute_entry(conflicting, now_ms=NOW + 1000)
        assert first.state == "filled"
    finally:
        await repository.close()

@pytest.mark.asyncio
async def test_concurrent_paper_entries_cannot_both_use_the_same_pre_fill_risk_snapshot():
    repository = await initialized_ledger()
    try:
        service = make_service(repository)
        requests = [
            PaperEntryRequest(
                pair="btc_jpy",
                strategy="trend_pullback",
                idempotency_key="entry-concurrent-01",
            ),
            PaperEntryRequest(
                pair="btc_jpy",
                strategy="trend_pullback",
                idempotency_key="entry-concurrent-02",
            ),
        ]
        results = await asyncio.gather(
            *(service.execute_entry(item, now_ms=NOW) for item in requests)
        )
        snapshot = await repository.get_portfolio_snapshot()

        assert sorted(item.state for item in results) == ["blocked", "filled"]
        blocked = next(item for item in results if item.state == "blocked")
        assert "position_already_open_for_pair" in blocked.rejection_reasons
        assert len(snapshot.recent_orders) == 1
        assert len(snapshot.open_positions) == 1
    finally:
        await repository.close()

