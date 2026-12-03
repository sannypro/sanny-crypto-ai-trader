from decimal import Decimal

import pytest

from sanny_crypto.paper.storage import (
    InsufficientPaperCashError,
    InsufficientPaperPositionError,
    SQLAlchemyPaperLedgerRepository,
)

NOW = 1_800_000_000_000


@pytest.mark.asyncio
async def test_paper_ledger_initializes_virtual_cash_once():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        first = await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        second = await repository.initialize(
            initial_cash_jpy=Decimal("250000"), quote_currency="JPY", now_ms=NOW + 10,
        )
        snapshot = await repository.get_portfolio_snapshot()

        assert first.initial_cash_jpy == Decimal("100000")
        assert second.initial_cash_jpy == Decimal("100000")
        assert snapshot.account.cash_balance_jpy == Decimal("100000")
        assert len(snapshot.recent_ledger_entries) == 1
        assert snapshot.recent_ledger_entries[0].entry_type == "initial_deposit"
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_buy_and_sell_update_cash_position_and_realized_pnl_atomically():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        buy, created = await repository.record_fill(
            pair="BTC_JPY", side="buy", quantity=Decimal("0.005"),
            price=Decimal("10000000"), fee_jpy=Decimal("50"),
            idempotency_key="buy-001", now_ms=NOW + 1,
        )
        assert created is True
        assert buy.status == "filled"

        sell, created = await repository.record_fill(
            pair="btc_jpy", side="sell", quantity=Decimal("0.002"),
            price=Decimal("10500000"), fee_jpy=Decimal("21"),
            idempotency_key="sell-001", now_ms=NOW + 2,
        )
        assert created is True
        snapshot = await repository.get_portfolio_snapshot()

        assert snapshot.account.cash_balance_jpy == Decimal("70929")
        assert len(snapshot.open_positions) == 1
        position = snapshot.open_positions[0]
        assert position.quantity == Decimal("0.003")
        assert position.average_entry_price == Decimal("10010000")
        assert position.cost_basis_jpy == Decimal("30030")
        assert position.realized_pnl_jpy == Decimal("959")
        assert len(snapshot.recent_orders) == 2
        assert len(snapshot.recent_fills) == 2
        assert sell.filled_quantity == Decimal("0.002")
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_fill_idempotency_prevents_duplicate_cash_and_position_changes():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        first, first_created = await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="same-request", now_ms=NOW + 1,
        )
        second, second_created = await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="same-request", now_ms=NOW + 2,
        )
        snapshot = await repository.get_portfolio_snapshot()

        assert first_created is True
        assert second_created is False
        assert first.order_id == second.order_id
        assert snapshot.account.cash_balance_jpy == Decimal("89990")
        assert snapshot.open_positions[0].quantity == Decimal("0.001")
        assert len(snapshot.recent_orders) == 1
        assert len(snapshot.recent_fills) == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_ledger_rejects_insufficient_cash_and_overselling_without_partial_writes():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("1000"), quote_currency="JPY", now_ms=NOW,
        )
        with pytest.raises(InsufficientPaperCashError):
            await repository.record_fill(
                pair="btc_jpy", side="buy", quantity=Decimal("1"),
                price=Decimal("10000"), fee_jpy=Decimal("1"),
                idempotency_key="too-expensive", now_ms=NOW + 1,
            )
        with pytest.raises(InsufficientPaperPositionError):
            await repository.record_fill(
                pair="btc_jpy", side="sell", quantity=Decimal("0.1"),
                price=Decimal("10000"), fee_jpy=Decimal("1"),
                idempotency_key="no-position", now_ms=NOW + 2,
            )

        snapshot = await repository.get_portfolio_snapshot()
        assert snapshot.account.cash_balance_jpy == Decimal("1000")
        assert snapshot.open_positions == []
        assert snapshot.recent_orders == []
        assert snapshot.recent_fills == []
        assert len(snapshot.recent_ledger_entries) == 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_paper_ledger_rejects_idempotency_key_reuse_for_different_fill():
    repository = SQLAlchemyPaperLedgerRepository("sqlite+aiosqlite:///:memory:")
    try:
        await repository.initialize(
            initial_cash_jpy=Decimal("100000"), quote_currency="JPY", now_ms=NOW,
        )
        await repository.record_fill(
            pair="btc_jpy", side="buy", quantity=Decimal("0.001"),
            price=Decimal("10000000"), fee_jpy=Decimal("10"),
            idempotency_key="immutable-key", now_ms=NOW + 1,
        )
        with pytest.raises(ValueError, match="different paper fill"):
            await repository.record_fill(
                pair="btc_jpy", side="buy", quantity=Decimal("0.002"),
                price=Decimal("10000000"), fee_jpy=Decimal("20"),
                idempotency_key="immutable-key", now_ms=NOW + 2,
            )
    finally:
        await repository.close()
