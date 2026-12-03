import asyncio
from decimal import Decimal

import pytest

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus
from sanny_crypto.exchange.bitbank.models import OrderBook, OrderBookLevel, Ticker
from sanny_crypto.microstructure.engine import OrderBookMicrostructureEngine
from sanny_crypto.paper.execution import PaperExecutionSimulator
from sanny_crypto.paper.manager import PaperPositionManager
from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository

NOW = 1_800_000_000_000


def ticker(*, last, timestamp=NOW):
    price = Decimal(last)
    return Ticker(
        pair="btc_jpy",
        sell=price + Decimal("1000"),
        buy=price - Decimal("1000"),
        high=price + Decimal("100000"),
        low=price - Decimal("100000"),
        open=price,
        last=price,
        vol=Decimal("100"),
        timestamp=timestamp,
    )


def book(*, bid, ask, timestamp=NOW, bid_amount="0.02", ask_amount="0.02"):
    return OrderBook(
        pair="btc_jpy",
        bids=[OrderBookLevel(price=Decimal(bid), amount=Decimal(bid_amount))],
        asks=[OrderBookLevel(price=Decimal(ask), amount=Decimal(ask_amount))],
        timestamp=timestamp,
        sequence_id=f"seq-{timestamp}",
    )


class FakeMarketClient:
    def __init__(self, current_ticker, current_book):
        self.current_ticker = current_ticker
        self.current_book = current_book

    async def get_tickers(self, quote_currency=None):
        return [self.current_ticker]

    async def get_depth(self, pair):
        return self.current_book


class FakeCatalogClient:
    async def get_pairs(self):
        return [
            BitbankPairInfo(
                name="btc_jpy",
                base_asset="btc",
                quote_asset="jpy",
                maker_fee_rate_quote=Decimal("0.0012"),
                taker_fee_rate_quote=Decimal("0.0012"),
                unit_amount=Decimal("0.0001"),
                is_enabled=True,
            )
        ]

    async def get_statuses(self):
        return [BitbankPairStatus(pair="btc_jpy", status="NORMAL", min_amount=Decimal("0.0001"))]


def manager(repository, market):
    simulator = PaperExecutionSimulator(
        maximum_book_age_seconds=15,
        maximum_slippage_bps=Decimal("40"),
    )
    return PaperPositionManager(
        paper_ledger_repository=repository,
        market_client=market,
        catalog_client=FakeCatalogClient(),
        paper_execution_simulator=simulator,
        microstructure_engine=OrderBookMicrostructureEngine(
            maximum_book_age_seconds=15,
            maximum_slippage_bps=Decimal("40"),
            maximum_ticker_dislocation_bps=Decimal("50"),
        ),
        fallback_fee_bps_per_side=Decimal("12"),
        minimum_order_notional_jpy=Decimal("1000"),
        maximum_ticker_age_seconds=90,
        quote_currency="JPY",
    )


async def seed_position(repository, *, trailing_stop_bps=Decimal("100"), quantity="0.005"):
    await repository.initialize(
        initial_cash_jpy=Decimal("100000"),
        quote_currency="JPY",
        now_ms=NOW - 10,
    )
    await repository.get_risk_snapshot(
        mark_prices_jpy={},
        now_ms=NOW - 9,
    )
    await repository.record_fill(
        pair="btc_jpy",
        side="buy",
        quantity=Decimal(quantity),
        price=Decimal("10000000"),
        fee_jpy=Decimal(quantity) * Decimal("10000000") * Decimal("12") / Decimal("10000"),
        idempotency_key="seed-entry-position",
        now_ms=NOW - 5,
        metadata_json={"strategy": "trend_pullback"},
        position_rules={
            "stop_price_jpy": Decimal("9900000"),
            "target_price_jpy": Decimal("10200000"),
            "trailing_stop_bps": trailing_stop_bps,
            "high_watermark_price_jpy": Decimal("10000000"),
            "unit_amount": Decimal("0.0001"),
            "minimum_amount": Decimal("0.0001"),
        },
    )


@pytest.mark.asyncio
async def test_first_take_profit_closes_half_once_and_persists_target_state(tmp_path):
    database_url = f"sqlite+aiosqlite:///{tmp_path / 'paper-take-profit.db'}"
    repository = SQLAlchemyPaperLedgerRepository(database_url)
    try:
        await seed_position(repository)
        market = FakeMarketClient(
            ticker(last="10250000"),
            book(bid="10249000", ask="10251000"),
        )
        manager_service = manager(repository, market)

        first = await manager_service.manage_positions(now_ms=NOW)
        snapshot = await repository.get_portfolio_snapshot()
        position = snapshot.open_positions[0]

        assert first.checked_positions == 1
        assert first.exited_count == 1
        assert first.actions[0].state == "partial_exit"
        assert first.actions[0].reason == "take_profit_partial"
        assert first.actions[0].exit_quantity == Decimal("0.0025")
        assert position.quantity == Decimal("0.0025")
        assert position.target_triggered is True
        assert position.controls_active is True

        second = await manager_service.manage_positions(now_ms=NOW + 1000)
        snapshot = await repository.get_portfolio_snapshot()
        assert second.actions[0].state == "holding"
        assert len(snapshot.recent_orders) == 2
        assert snapshot.open_positions[0].quantity == Decimal("0.0025")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_trailing_stop_recovers_after_repository_restart_and_closes_remaining_quantity(tmp_path):
    database_url = f"sqlite+aiosqlite:///{tmp_path / 'paper-trailing.db'}"
    first_repository = SQLAlchemyPaperLedgerRepository(database_url)
    await seed_position(first_repository, trailing_stop_bps=Decimal("100"))
    first_manager = manager(
        first_repository,
        FakeMarketClient(
            ticker(last="10250000"),
            book(bid="10249000", ask="10251000"),
        ),
    )
    partial = await first_manager.manage_positions(now_ms=NOW)
    assert partial.actions[0].state == "partial_exit"
    await first_repository.close()

    recovered_repository = SQLAlchemyPaperLedgerRepository(database_url)
    try:
        recovered_positions = await recovered_repository.get_open_positions_for_management()
        assert len(recovered_positions) == 1
        assert recovered_positions[0].target_triggered is True
        assert recovered_positions[0].high_watermark_price_jpy == Decimal("10250000")
        assert recovered_positions[0].quantity == Decimal("0.0025")

        recovered_manager = manager(
            recovered_repository,
            FakeMarketClient(
                ticker(last="10140000", timestamp=NOW + 1000),
                book(
                    bid="10139000",
                    ask="10141000",
                    timestamp=NOW + 1000,
                ),
            ),
        )
        result = await recovered_manager.manage_positions(now_ms=NOW + 1000)
        snapshot = await recovered_repository.get_portfolio_snapshot()

        assert result.actions[0].state == "closed"
        assert result.actions[0].reason == "trailing_stop"
        assert result.actions[0].exit_quantity == Decimal("0.0025")
        assert snapshot.open_positions == []
        assert len(snapshot.recent_orders) == 3
        assert snapshot.recent_fills[-1].side == "sell"
    finally:
        await recovered_repository.close()


@pytest.mark.asyncio
async def test_static_stop_loss_closes_position_and_records_realized_loss(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-stop-loss.db'}"
    )
    try:
        await seed_position(repository, trailing_stop_bps=Decimal("0"))
        service = manager(
            repository,
            FakeMarketClient(
                ticker(last="9800000"),
                book(bid="9799000", ask="9801000"),
            ),
        )
        result = await service.manage_positions(now_ms=NOW)
        snapshot = await repository.get_portfolio_snapshot()
        assert result.actions[0].state == "closed"
        assert result.actions[0].reason == "stop_loss"
        assert snapshot.open_positions == []
        risk_snapshot = await repository.get_risk_snapshot(mark_prices_jpy={}, now_ms=NOW)
        assert risk_snapshot.consecutive_losses == 1
        assert risk_snapshot.last_loss_at_ms == NOW
        assert risk_snapshot.daily_pnl_jpy < 0
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_stale_ticker_blocks_exit_without_creating_a_sell(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-stale-exit.db'}"
    )
    try:
        await seed_position(repository)
        service = manager(
            repository,
            FakeMarketClient(
                ticker(last="9800000", timestamp=NOW - 120_000),
                book(bid="9799000", ask="9801000"),
            ),
        )
        result = await service.manage_positions(now_ms=NOW)
        snapshot = await repository.get_portfolio_snapshot()

        assert result.actions[0].state == "blocked"
        assert result.actions[0].reason == "ticker_stale_or_future_dated"
        assert len(snapshot.recent_orders) == 1
        assert snapshot.open_positions[0].quantity == Decimal("0.005")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_missing_persisted_exit_controls_fail_closed(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-no-controls.db'}"
    )
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"),
            quote_currency="JPY",
            now_ms=NOW - 10,
        )
        await repository.record_fill(
            pair="btc_jpy",
            side="buy",
            quantity=Decimal("0.001"),
            price=Decimal("10000000"),
            fee_jpy=Decimal("12"),
            idempotency_key="legacy-position-without-controls",
            now_ms=NOW - 5,
        )
        service = manager(
            repository,
            FakeMarketClient(
                ticker(last="9800000"),
                book(bid="9799000", ask="9801000"),
            ),
        )
        result = await service.manage_positions(now_ms=NOW)
        snapshot = await repository.get_portfolio_snapshot()

        assert result.actions[0].state == "blocked"
        assert result.actions[0].reason == "persisted_exit_controls_unavailable"
        assert len(snapshot.recent_orders) == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_concurrent_manage_requests_do_not_duplicate_partial_target_exit(tmp_path):
    repository = SQLAlchemyPaperLedgerRepository(
        f"sqlite+aiosqlite:///{tmp_path / 'paper-concurrent-exits.db'}"
    )
    try:
        await seed_position(repository)
        service = manager(
            repository,
            FakeMarketClient(
                ticker(last="10250000"),
                book(bid="10249000", ask="10251000"),
            ),
        )
        first, second = await asyncio.gather(
            service.manage_positions(now_ms=NOW),
            service.manage_positions(now_ms=NOW),
        )
        snapshot = await repository.get_portfolio_snapshot()
        assert sum(item.exited_count for item in (first, second)) == 1
        assert len(snapshot.recent_orders) == 2
        assert snapshot.open_positions[0].quantity == Decimal("0.0025")
        assert snapshot.open_positions[0].target_triggered is True
    finally:
        await repository.close()


def test_partial_exit_rounding_closes_full_position_if_remainder_would_be_dust():
    partial = PaperPositionManager._partial_exit_quantity(
        quantity=Decimal("0.00015"),
        unit_amount=Decimal("0.0001"),
        minimum_amount=Decimal("0.0001"),
        mark_price=Decimal("10000000"),
        minimum_notional_jpy=Decimal("1000"),
    )
    assert partial == Decimal("0.00015")
