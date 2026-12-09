"""Transactional paper ledger persistence for SQLite and PostgreSQL."""

import hashlib
from datetime import datetime, time as datetime_time
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo
from uuid import uuid4

from sqlalchemy import (
    and_,
    BigInteger,
    Boolean,
    cast,
    case,
    Column,
    ForeignKey,
    Index,
    inspect as sqlalchemy_inspect,
    JSON,
    MetaData,
    Numeric,
    String,
    Table,
    text,
    select,
    update,
    func,
    or_,
    true,
)
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from sanny_crypto.database import create_database_engine, initialize_metadata

from sanny_crypto.risk.models import PaperPortfolioSnapshot
from sanny_crypto.paper.models import (
    PaperAccountResponse,
    PaperFillResponse,
    PaperLedgerEntryResponse,
    PaperOrderResponse,
    PaperPortfolioResponse,
    PaperPositionResponse,
)

DEFAULT_PAPER_ACCOUNT_ID = "default"
STALE_SCHEDULER_JOB_TIMEOUT_MS = 60 * 60 * 1000
AMOUNT = Numeric(38, 18)

metadata = MetaData()
paper_accounts = Table(
    "paper_accounts",
    metadata,
    Column("account_id", String(40), primary_key=True),
    Column("quote_currency", String(12), nullable=False),
    Column("initial_cash_jpy", AMOUNT, nullable=False),
    Column("cash_balance_jpy", AMOUNT, nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Column("updated_at_ms", BigInteger, nullable=False),
)
paper_orders = Table(
    "paper_orders",
    metadata,
    Column("order_id", String(64), primary_key=True),
    Column("account_id", String(40), ForeignKey("paper_accounts.account_id"), nullable=False),
    Column("idempotency_key", String(128), nullable=False, unique=True),
    Column("pair", String(40), nullable=False),
    Column("side", String(8), nullable=False),
    Column("order_type", String(12), nullable=False),
    Column("requested_quantity", AMOUNT, nullable=False),
    Column("filled_quantity", AMOUNT, nullable=False),
    Column("average_fill_price", AMOUNT, nullable=False),
    Column("fee_paid_jpy", AMOUNT, nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Column("updated_at_ms", BigInteger, nullable=False),
    Column("metadata_json", JSON, nullable=False),
)
Index("ix_paper_orders_account_created", paper_orders.c.account_id, paper_orders.c.created_at_ms)
Index("ix_paper_orders_pair_created", paper_orders.c.pair, paper_orders.c.created_at_ms)

paper_fills = Table(
    "paper_fills",
    metadata,
    Column("fill_id", String(64), primary_key=True),
    Column("order_id", String(64), ForeignKey("paper_orders.order_id"), nullable=False),
    Column("account_id", String(40), ForeignKey("paper_accounts.account_id"), nullable=False),
    Column("pair", String(40), nullable=False),
    Column("side", String(8), nullable=False),
    Column("quantity", AMOUNT, nullable=False),
    Column("price", AMOUNT, nullable=False),
    Column("notional_jpy", AMOUNT, nullable=False),
    Column("fee_jpy", AMOUNT, nullable=False),
    Column("timestamp_ms", BigInteger, nullable=False),
)
Index("ix_paper_fills_account_timestamp", paper_fills.c.account_id, paper_fills.c.timestamp_ms)
Index("ix_paper_fills_order_id", paper_fills.c.order_id)

paper_positions = Table(
    "paper_positions",
    metadata,
    Column("account_id", String(40), ForeignKey("paper_accounts.account_id"), primary_key=True),
    Column("pair", String(40), primary_key=True),
    Column("quantity", AMOUNT, nullable=False),
    Column("average_entry_price", AMOUNT, nullable=False),
    Column("cost_basis_jpy", AMOUNT, nullable=False),
    Column("realized_pnl_jpy", AMOUNT, nullable=False),
    Column("opened_at_ms", BigInteger, nullable=False),
    Column("updated_at_ms", BigInteger, nullable=False),
    Column("entry_order_id", String(64), nullable=True),
)
Index("ix_paper_positions_account_quantity", paper_positions.c.account_id, paper_positions.c.quantity)

paper_position_lots = Table(
    "paper_position_lots",
    metadata,
    Column("lot_id", String(64), primary_key=True),
    Column("account_id", String(40), ForeignKey("paper_accounts.account_id"), nullable=False),
    Column("pair", String(40), nullable=False),
    Column("entry_order_id", String(64), ForeignKey("paper_orders.order_id"), nullable=True),
    Column("quantity_remaining", AMOUNT, nullable=False),
    Column("cost_basis_remaining_jpy", AMOUNT, nullable=False),
    Column("opened_at_ms", BigInteger, nullable=False),
)
Index(
    "ix_paper_position_lots_fifo",
    paper_position_lots.c.account_id,
    paper_position_lots.c.pair,
    paper_position_lots.c.opened_at_ms,
)
Index("ix_paper_position_lots_entry_order_id", paper_position_lots.c.entry_order_id)


paper_position_controls = Table(
    "paper_position_controls",
    metadata,
    Column("account_id", String(40), ForeignKey("paper_accounts.account_id"), primary_key=True),
    Column("pair", String(40), primary_key=True),
    Column("stop_price_jpy", AMOUNT, nullable=False),
    Column("target_price_jpy", AMOUNT, nullable=False),
    Column("trailing_stop_bps", AMOUNT, nullable=False),
    Column("high_watermark_price_jpy", AMOUNT, nullable=False),
    Column("target_triggered", Boolean, nullable=False, default=False),
    Column("active", Boolean, nullable=False, default=True),
    Column("unit_amount", AMOUNT, nullable=False),
    Column("minimum_amount", AMOUNT, nullable=False),
    Column("updated_at_ms", BigInteger, nullable=False),
)

paper_ledger_entries = Table(
    "paper_ledger_entries",
    metadata,
    Column("entry_id", String(64), primary_key=True),
    Column("account_id", String(40), ForeignKey("paper_accounts.account_id"), nullable=False),
    Column("order_id", String(64), ForeignKey("paper_orders.order_id"), nullable=True),
    Column("fill_id", String(64), ForeignKey("paper_fills.fill_id"), nullable=True),
    Column("entry_type", String(24), nullable=False),
    Column("amount_jpy", AMOUNT, nullable=False),
    Column("balance_after_jpy", AMOUNT, nullable=False),
    Column("timestamp_ms", BigInteger, nullable=False),
    Column("metadata_json", JSON, nullable=False),
)
Index("ix_paper_ledger_account_timestamp", paper_ledger_entries.c.account_id, paper_ledger_entries.c.timestamp_ms)
Index("ix_paper_ledger_entries_order_id", paper_ledger_entries.c.order_id)
Index("ix_paper_ledger_entries_fill_id", paper_ledger_entries.c.fill_id)


paper_daily_risk_sessions = Table(
    "paper_daily_risk_sessions",
    metadata,
    Column("account_id", String(40), ForeignKey("paper_accounts.account_id"), primary_key=True),
    Column("session_date", String(10), primary_key=True),
    Column("starting_equity_jpy", AMOUNT, nullable=False),
    Column("started_at_ms", BigInteger, nullable=False),
)

paper_realized_exits = Table(
    "paper_realized_exits",
    metadata,
    Column("exit_id", String(64), primary_key=True),
    Column("account_id", String(40), ForeignKey("paper_accounts.account_id"), nullable=False),
    Column("pair", String(40), nullable=False),
    Column("quantity", AMOUNT, nullable=False),
    Column("realized_pnl_jpy", AMOUNT, nullable=False),
    Column("timestamp_ms", BigInteger, nullable=False),
    Column("entry_order_id", String(64), nullable=True),
    Column("sell_order_id", String(64), ForeignKey("paper_orders.order_id"), nullable=True),
)
Index("ix_paper_realized_exits_account_timestamp", paper_realized_exits.c.account_id, paper_realized_exits.c.timestamp_ms)




paper_worker_leases = Table(
    "paper_worker_leases",
    metadata,
    Column("lease_name", String(64), primary_key=True),
    Column("owner_id", String(64), nullable=True),
    Column("lease_until_ms", BigInteger, nullable=False),
    Column("updated_at_ms", BigInteger, nullable=False),
)


paper_scheduler_jobs = Table(
    "paper_scheduler_jobs",
    metadata,
    Column("job_name", String(64), primary_key=True),
    Column("last_started_at_ms", BigInteger, nullable=False, default=0),
    Column("last_completed_at_ms", BigInteger, nullable=True),
    Column("last_success_at_ms", BigInteger, nullable=True),
    Column("last_state", String(32), nullable=False, default="never_run"),
    Column("last_error", String(240), nullable=True),
)

# Stores a source-derived timestamp-set fingerprint independently of scheduler
# status. Legacy completed scheduler rows intentionally have no verified record.
paper_backfill_checkpoints = Table(
    "paper_backfill_checkpoints",
    metadata,
    Column("job_name", String(64), primary_key=True),
    Column("fingerprint_version", BigInteger, nullable=False),
    Column("expected_count", BigInteger, nullable=False),
    Column("timestamp_digest", String(64), nullable=False),
    Column("expected_timestamps_ms", JSON, nullable=False),
    Column("updated_at_ms", BigInteger, nullable=False),
)

paper_entry_decision_audits = Table(
    "paper_entry_decision_audits",
    metadata,
    Column("audit_id", String(32), primary_key=True),
    Column("generated_at_ms", BigInteger, nullable=False),
    Column("state", String(32), nullable=False),
    Column("scanner_eligible_pairs", BigInteger, nullable=False, default=0),
    Column("pairs_evaluated", BigInteger, nullable=False, default=0),
    Column("selected_pair", String(40), nullable=True),
    Column("selected_strategy", String(40), nullable=True),
    Column("selection_status", String(32), nullable=True),
    Column("gemini_assessments_json", JSON, nullable=False),
    Column("python_validations_json", JSON, nullable=False),
    Column("rejection_reasons_json", JSON, nullable=False),
    Column("execution_summary_json", JSON, nullable=True),
    Column("decision_summary_json", JSON, nullable=True),
)
Index(
    "ix_paper_entry_decisions_generated",
    paper_entry_decision_audits.c.generated_at_ms,
)

paper_shadow_trade_outcomes = Table(
    "paper_shadow_trade_outcomes",
    metadata,
    Column("shadow_id", String(32), primary_key=True),
    Column(
        "audit_id",
        String(32),
        ForeignKey("paper_entry_decision_audits.audit_id"),
        nullable=False,
    ),
    Column("generated_at_ms", BigInteger, nullable=False),
    Column("pair", String(40), nullable=False),
    Column("strategy", String(40), nullable=True),
    Column("blocked_stage", String(24), nullable=False),
    Column("rejection_reasons_json", JSON, nullable=False),
    Column("entry_price_jpy", AMOUNT, nullable=False),
    Column("entry_price_source", String(24), nullable=False),
    Column("fee_bps_per_side", AMOUNT, nullable=False),
    Column("slippage_bps_per_side", AMOUNT, nullable=False),
    Column("spread_cost_bps", AMOUNT, nullable=False),
    Column("reference_notional_jpy", AMOUNT, nullable=False),
    Column("horizon_results_json", JSON, nullable=False),
    Column("all_horizons_resolved", Boolean, nullable=False, default=False),
    Column("created_at_ms", BigInteger, nullable=False),
    Column("updated_at_ms", BigInteger, nullable=False),
)
Index(
    "ix_paper_shadow_trades_created",
    paper_shadow_trade_outcomes.c.created_at_ms,
)
Index(
    "ix_paper_shadow_trades_pair_created",
    paper_shadow_trade_outcomes.c.pair,
    paper_shadow_trade_outcomes.c.created_at_ms,
)
Index("ix_paper_shadow_trades_audit_id", paper_shadow_trade_outcomes.c.audit_id)

class InsufficientPaperCashError(ValueError):
    """A paper BUY would make the virtual cash balance negative."""


class InsufficientPaperPositionError(ValueError):
    """A paper SELL would exceed the currently open virtual position."""


class PaperPositionLotReconciliationError(ValueError):
    """Persisted FIFO lots do not reconcile to the aggregate open position."""


class PaperExitAlreadyTriggeredError(ValueError):
    """A partial target exit was already recorded by another management pass."""


class SQLAlchemyPaperLedgerRepository:
    """Atomic virtual-cash and position accounting; it has no exchange client."""

    def __init__(self, database_url: str, *, engine: AsyncEngine | None = None) -> None:
        self.engine = engine or create_database_engine(database_url)
        self._owns_engine = engine is None

    async def initialize(
        self,
        *,
        initial_cash_jpy: Decimal = Decimal("100000"),
        quote_currency: str = "JPY",
        now_ms: int,
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> PaperAccountResponse:
        initial_cash = self._decimal(initial_cash_jpy, "initial cash")
        if initial_cash <= 0 or not quote_currency.strip():
            raise ValueError("Initial paper cash and quote currency must be valid.")
        async with self.engine.begin() as connection:
            await initialize_metadata(connection, metadata)
            if connection.dialect.name == "postgresql":
                # Nullable migration columns preserve existing rows without inventing history.
                await connection.execute(text(
                    "ALTER TABLE public.paper_positions "
                    "ADD COLUMN IF NOT EXISTS entry_order_id VARCHAR(64)"
                ))
                await connection.execute(text(
                    "ALTER TABLE public.paper_realized_exits "
                    "ADD COLUMN IF NOT EXISTS entry_order_id VARCHAR(64)"
                ))
                await connection.execute(text(
                    "ALTER TABLE public.paper_realized_exits "
                    "ADD COLUMN IF NOT EXISTS sell_order_id VARCHAR(64)"
                ))
                await connection.execute(text(
                    "ALTER TABLE public.paper_entry_decision_audits "
                    "ADD COLUMN IF NOT EXISTS decision_summary_json JSONB"
                ))
                # initialize_metadata() already enables RLS and conditionally revokes
                # public/anon/authenticated grants for every table in this metadata.
                # Repeating unconditional REVOKE statements here causes redundant
                # PostgREST schema reload notifications on every application startup.
            elif connection.dialect.name == "sqlite":
                # SQLite CREATE TABLE IF NOT EXISTS does not add columns to an existing table.
                migrations = (
                    ("paper_positions", "entry_order_id", "VARCHAR(64)"),
                    ("paper_realized_exits", "entry_order_id", "VARCHAR(64)"),
                    ("paper_realized_exits", "sell_order_id", "VARCHAR(64)"),
                    ("paper_entry_decision_audits", "decision_summary_json", "JSON"),
                )
                for table_name, column_name, column_type in migrations:
                    existing_columns = await connection.run_sync(
                        lambda sync_connection, name=table_name: {
                            item["name"]
                            for item in sqlalchemy_inspect(sync_connection).get_columns(name)
                        }
                    )
                    if column_name not in existing_columns:
                        await connection.execute(text(
                            f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}"
                        ))
            # Existing aggregate positions predate lot tracking. Preserve their remaining
            # quantity/cost as one explicitly unattributed legacy lot; never infer a strategy.
            active_positions = (await connection.execute(
                select(paper_positions).where(paper_positions.c.quantity > 0)
            )).mappings().all()
            for position in active_positions:
                existing_lots = (await connection.execute(
                    select(paper_position_lots).where(
                        paper_position_lots.c.account_id == position["account_id"],
                        paper_position_lots.c.pair == position["pair"],
                        paper_position_lots.c.quantity_remaining > 0,
                    )
                )).mappings().all()
                lot_quantity = sum(
                    (Decimal(item["quantity_remaining"]) for item in existing_lots),
                    Decimal("0"),
                )
                if not existing_lots:
                    await connection.execute(paper_position_lots.insert().values(
                        lot_id=uuid4().hex,
                        account_id=position["account_id"],
                        pair=position["pair"],
                        entry_order_id=None,
                        quantity_remaining=Decimal(position["quantity"]),
                        cost_basis_remaining_jpy=Decimal(position["cost_basis_jpy"]),
                        opened_at_ms=int(position["opened_at_ms"]),
                    ))
                elif lot_quantity != Decimal(position["quantity"]):
                    raise PaperPositionLotReconciliationError(
                        f"Legacy position {position['pair']} has {position['quantity']} "
                        f"units but its open lots contain {lot_quantity}."
                    )

            values = {
                "account_id": account_id,
                "quote_currency": quote_currency.strip().upper(),
                "initial_cash_jpy": initial_cash,
                "cash_balance_jpy": initial_cash,
                "created_at_ms": now_ms,
                "updated_at_ms": now_ms,
            }
            inserted = await self._insert_if_absent(connection, paper_accounts, values, ["account_id"])
            if inserted:
                await connection.execute(paper_ledger_entries.insert().values(
                    entry_id=f"initial-{account_id}",
                    account_id=account_id,
                    order_id=None,
                    fill_id=None,
                    entry_type="initial_deposit",
                    amount_jpy=initial_cash,
                    balance_after_jpy=initial_cash,
                    timestamp_ms=now_ms,
                    metadata_json={"source": "configured_virtual_starting_balance"},
                ))
            row = (await connection.execute(
                select(paper_accounts).where(paper_accounts.c.account_id == account_id)
            )).mappings().one()
        return PaperAccountResponse.model_validate(dict(row))

    @staticmethod
    def _decimal(value: Decimal | str | int, name: str) -> Decimal:
        try:
            result = Decimal(value)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError(f"{name} must be a valid decimal number.") from exc
        if not result.is_finite():
            raise ValueError(f"{name} must be finite.")
        return result

    async def _insert_if_absent(self, connection, table, values: dict, conflict_columns: list[str]) -> bool:
        dialect = self.engine.dialect.name
        if dialect == "sqlite":
            statement = sqlite_insert(table).values(**values).on_conflict_do_nothing(
                index_elements=conflict_columns
            )
        elif dialect == "postgresql":
            statement = postgresql_insert(table).values(**values).on_conflict_do_nothing(
                index_elements=conflict_columns
            )
        else:
            raise RuntimeError(f"Unsupported paper-ledger database dialect: {dialect}")
        result = await connection.execute(statement)
        return result.rowcount == 1

    async def record_fill(
        self,
        *,
        pair: str,
        side: str,
        quantity: Decimal,
        price: Decimal,
        fee_jpy: Decimal,
        idempotency_key: str,
        now_ms: int,
        metadata_json: dict | None = None,
        position_rules: dict | None = None,
        control_updates: dict | None = None,
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> tuple[PaperOrderResponse, bool]:
        """Record one fully simulated market fill exactly once in a single DB transaction."""
        normalized_pair = pair.strip().lower()
        normalized_side = side.strip().lower()
        qty = self._decimal(quantity, "quantity")
        fill_price = self._decimal(price, "fill price")
        fee = self._decimal(fee_jpy, "fee")
        if not normalized_pair or normalized_side not in {"buy", "sell"}:
            raise ValueError("Paper fills require a pair and a buy/sell side.")
        if qty <= 0 or fill_price <= 0 or fee < 0:
            raise ValueError("Paper fill quantity/price must be positive and fee cannot be negative.")
        if not idempotency_key or len(idempotency_key) > 128:
            raise ValueError("Idempotency key must contain 1 to 128 characters.")
        notional = qty * fill_price
        if fee > notional:
            raise ValueError("Paper fee cannot exceed fill notional.")
        order_id = uuid4().hex
        fill_id = uuid4().hex
        order_metadata = dict(metadata_json or {})

        async with self.engine.begin() as connection:
            account_row = (await connection.execute(
                select(paper_accounts)
                .where(paper_accounts.c.account_id == account_id)
                .with_for_update()
            )).mappings().first()
            if account_row is None:
                raise LookupError("Paper account is not initialized.")

            existing = (await connection.execute(
                select(paper_orders).where(paper_orders.c.idempotency_key == idempotency_key)
            )).mappings().first()
            if existing is not None:
                existing_order = dict(existing)
                same_request = (
                    existing_order["account_id"] == account_id
                    and existing_order["pair"] == normalized_pair
                    and existing_order["side"] == normalized_side
                    and Decimal(existing_order["requested_quantity"]) == qty
                    and Decimal(existing_order["average_fill_price"]) == fill_price
                    and Decimal(existing_order["fee_paid_jpy"]) == fee
                )
                if not same_request:
                    raise ValueError("Idempotency key is already used by a different paper fill.")
                return self._order_model(existing_order), False

            cash_before = Decimal(account_row["cash_balance_jpy"])
            position_row = (await connection.execute(
                select(paper_positions)
                .where(
                    paper_positions.c.account_id == account_id,
                    paper_positions.c.pair == normalized_pair,
                )
                .with_for_update()
            )).mappings().first()
            existing_position = dict(position_row) if position_row is not None else None

            exit_allocations: list[dict] = []
            if normalized_side == "buy":
                cash_delta = -(notional + fee)
                if cash_before + cash_delta < 0:
                    raise InsufficientPaperCashError("Insufficient virtual cash for paper BUY plus fee.")
                old_quantity = Decimal(existing_position["quantity"]) if existing_position else Decimal("0")
                old_cost = Decimal(existing_position["cost_basis_jpy"]) if existing_position else Decimal("0")
                new_quantity = old_quantity + qty
                new_cost = old_cost + notional + fee
                new_average = new_cost / new_quantity
                opened_at_ms = (
                    int(existing_position["opened_at_ms"])
                    if existing_position and old_quantity > 0 else now_ms
                )
                realized_pnl = (
                    Decimal(existing_position["realized_pnl_jpy"])
                    if existing_position and old_quantity > 0 else Decimal("0")
                )
                entry_order_id = (
                    existing_position.get("entry_order_id")
                    if existing_position and old_quantity > 0
                    else order_id
                )
                entry_type = "buy_fill"
            else:
                if existing_position is None or Decimal(existing_position["quantity"]) < qty:
                    raise InsufficientPaperPositionError("Paper SELL quantity exceeds the open virtual position.")
                old_quantity = Decimal(existing_position["quantity"])
                remaining_quantity = old_quantity - qty
                cash_delta = notional - fee
                opened_at_ms = int(existing_position["opened_at_ms"])
                entry_type = "sell_fill"

                # Reconcile the aggregate position before consuming its FIFO entry lots.
                lot_rows = (await connection.execute(
                    select(paper_position_lots)
                    .where(
                        paper_position_lots.c.account_id == account_id,
                        paper_position_lots.c.pair == normalized_pair,
                        paper_position_lots.c.quantity_remaining > 0,
                    )
                    .order_by(
                        paper_position_lots.c.opened_at_ms.asc(),
                        paper_position_lots.c.lot_id.asc(),
                    )
                    .with_for_update()
                )).mappings().all()
                lot_quantity_total = sum(
                    (Decimal(lot["quantity_remaining"]) for lot in lot_rows),
                    Decimal("0"),
                )
                if lot_quantity_total != old_quantity:
                    raise PaperPositionLotReconciliationError(
                        f"Open position {normalized_pair} has {old_quantity} units, "
                        f"but FIFO lots contain {lot_quantity_total}."
                    )

                quantity_to_allocate = qty
                fee_to_allocate = fee
                realized_exit_pnl = Decimal("0")
                remaining_lot_states: dict[str, tuple[Decimal, Decimal]] = {}
                for lot in lot_rows:
                    if quantity_to_allocate <= 0:
                        break
                    lot_quantity = Decimal(lot["quantity_remaining"])
                    lot_cost_basis = Decimal(lot["cost_basis_remaining_jpy"])
                    allocated_quantity = min(lot_quantity, quantity_to_allocate)
                    allocated_basis = (
                        lot_cost_basis
                        if allocated_quantity == lot_quantity
                        else lot_cost_basis * allocated_quantity / lot_quantity
                    )
                    is_final_allocation = allocated_quantity == quantity_to_allocate
                    allocated_sell_fee = (
                        fee_to_allocate
                        if is_final_allocation
                        else fee * allocated_quantity / qty
                    )
                    remaining_quantity_for_lot = lot_quantity - allocated_quantity
                    remaining_basis_for_lot = lot_cost_basis - allocated_basis
                    allocation_pnl = (
                        allocated_quantity * fill_price
                        - allocated_sell_fee
                        - allocated_basis
                    )
                    remaining_lot_states[str(lot["lot_id"])] = (
                        remaining_quantity_for_lot,
                        remaining_basis_for_lot,
                    )
                    await connection.execute(update(paper_position_lots).where(
                        paper_position_lots.c.lot_id == lot["lot_id"]
                    ).values(
                        quantity_remaining=remaining_quantity_for_lot,
                        cost_basis_remaining_jpy=remaining_basis_for_lot,
                    ))
                    exit_allocations.append({
                        "quantity": allocated_quantity,
                        "realized_pnl_jpy": allocation_pnl,
                        "entry_order_id": lot["entry_order_id"],
                    })
                    realized_exit_pnl += allocation_pnl
                    fee_to_allocate -= allocated_sell_fee
                    quantity_to_allocate -= allocated_quantity

                if quantity_to_allocate != 0:
                    raise PaperPositionLotReconciliationError(
                        f"FIFO lots could not allocate the full {qty} unit SELL for {normalized_pair}."
                    )

                new_cost = Decimal("0")
                entry_order_id = None
                for lot in lot_rows:
                    remaining_lot_quantity, remaining_lot_cost = remaining_lot_states.get(
                        str(lot["lot_id"]),
                        (
                            Decimal(lot["quantity_remaining"]),
                            Decimal(lot["cost_basis_remaining_jpy"]),
                        ),
                    )
                    if remaining_lot_quantity > 0:
                        new_cost += remaining_lot_cost
                        if entry_order_id is None:
                            entry_order_id = lot["entry_order_id"]
                new_quantity = remaining_quantity
                new_average = new_cost / new_quantity if new_quantity > 0 else Decimal("0")
                realized_pnl = Decimal(existing_position["realized_pnl_jpy"]) + realized_exit_pnl
            cash_after = cash_before + cash_delta
            order_values = {
                "order_id": order_id,
                "account_id": account_id,
                "idempotency_key": idempotency_key,
                "pair": normalized_pair,
                "side": normalized_side,
                "order_type": "market",
                "requested_quantity": qty,
                "filled_quantity": qty,
                "average_fill_price": fill_price,
                "fee_paid_jpy": fee,
                "status": "filled",
                "created_at_ms": now_ms,
                "updated_at_ms": now_ms,
                "metadata_json": order_metadata,
            }
            await connection.execute(paper_orders.insert().values(**order_values))
            await connection.execute(paper_fills.insert().values(
                fill_id=fill_id,
                order_id=order_id,
                account_id=account_id,
                pair=normalized_pair,
                side=normalized_side,
                quantity=qty,
                price=fill_price,
                notional_jpy=notional,
                fee_jpy=fee,
                timestamp_ms=now_ms,
            ))
            if normalized_side == "buy":
                await connection.execute(paper_position_lots.insert().values(
                    lot_id=uuid4().hex,
                    account_id=account_id,
                    pair=normalized_pair,
                    entry_order_id=order_id,
                    quantity_remaining=qty,
                    cost_basis_remaining_jpy=notional + fee,
                    opened_at_ms=now_ms,
                ))
            else:
                for allocation in exit_allocations:
                    await connection.execute(paper_realized_exits.insert().values(
                        exit_id=uuid4().hex,
                        account_id=account_id,
                        pair=normalized_pair,
                        quantity=allocation["quantity"],
                        realized_pnl_jpy=allocation["realized_pnl_jpy"],
                        timestamp_ms=now_ms,
                        entry_order_id=allocation["entry_order_id"],
                        sell_order_id=order_id,
                    ))
            await connection.execute(paper_ledger_entries.insert().values(
                entry_id=uuid4().hex,
                account_id=account_id,
                order_id=order_id,
                fill_id=fill_id,
                entry_type=entry_type,
                amount_jpy=cash_delta,
                balance_after_jpy=cash_after,
                timestamp_ms=now_ms,
                metadata_json={"pair": normalized_pair, "side": normalized_side},
            ))
            await connection.execute(update(paper_accounts).where(
                paper_accounts.c.account_id == account_id
            ).values(cash_balance_jpy=cash_after, updated_at_ms=now_ms))

            position_values = {
                "account_id": account_id,
                "pair": normalized_pair,
                "quantity": new_quantity,
                "average_entry_price": new_average,
                "cost_basis_jpy": new_cost,
                "realized_pnl_jpy": realized_pnl,
                "opened_at_ms": opened_at_ms,
                "updated_at_ms": now_ms,
                "entry_order_id": entry_order_id,
            }
            if existing_position is None:
                await connection.execute(paper_positions.insert().values(**position_values))
            else:
                await connection.execute(update(paper_positions).where(
                    paper_positions.c.account_id == account_id,
                    paper_positions.c.pair == normalized_pair,
                ).values(**{
                    key: value for key, value in position_values.items()
                    if key not in {"account_id", "pair"}
                }))

            if normalized_side == "buy" and position_rules is not None:
                control_values = {
                    "account_id": account_id,
                    "pair": normalized_pair,
                    "stop_price_jpy": self._decimal(position_rules["stop_price_jpy"], "stop price"),
                    "target_price_jpy": self._decimal(position_rules["target_price_jpy"], "target price"),
                    "trailing_stop_bps": self._decimal(
                        position_rules.get("trailing_stop_bps", Decimal("0")), "trailing stop bps"
                    ),
                    "high_watermark_price_jpy": self._decimal(
                        position_rules.get("high_watermark_price_jpy", fill_price), "high watermark"
                    ),
                    "target_triggered": bool(position_rules.get("target_triggered", False)),
                    "active": True,
                    "unit_amount": self._decimal(position_rules.get("unit_amount", Decimal("0")), "unit amount"),
                    "minimum_amount": self._decimal(
                        position_rules.get("minimum_amount", Decimal("0")), "minimum amount"
                    ),
                    "updated_at_ms": now_ms,
                }
                if (
                    control_values["stop_price_jpy"] <= 0
                    or control_values["stop_price_jpy"] >= fill_price
                    or control_values["target_price_jpy"] <= fill_price
                    or control_values["trailing_stop_bps"] < 0
                    or control_values["unit_amount"] <= 0
                    or control_values["minimum_amount"] < 0
                ):
                    raise ValueError("Paper position exit rules are invalid.")
                inserted_control = await self._insert_if_absent(
                    connection, paper_position_controls, control_values,
                    ["account_id", "pair"],
                )
                if not inserted_control:
                    await connection.execute(update(paper_position_controls).where(
                        paper_position_controls.c.account_id == account_id,
                        paper_position_controls.c.pair == normalized_pair,
                    ).values(**{
                        key: value for key, value in control_values.items()
                        if key not in {"account_id", "pair"}
                    }))
            elif normalized_side == "sell":
                updates = dict(control_updates or {})
                if new_quantity <= 0:
                    updates["active"] = False
                if updates:
                    allowed = {
                        "high_watermark_price_jpy",
                        "target_triggered",
                        "active",
                        "updated_at_ms",
                    }
                    if set(updates) - allowed:
                        raise ValueError("Unsupported paper position control update.")
                    if "high_watermark_price_jpy" in updates:
                        updates["high_watermark_price_jpy"] = self._decimal(
                            updates["high_watermark_price_jpy"], "high watermark"
                        )
                    updates.setdefault("updated_at_ms", now_ms)
                    control_statement = update(paper_position_controls).where(
                        paper_position_controls.c.account_id == account_id,
                        paper_position_controls.c.pair == normalized_pair,
                        paper_position_controls.c.active.is_(True),
                    )
                    if updates.get("target_triggered") is True:
                        control_statement = control_statement.where(
                            paper_position_controls.c.target_triggered.is_(False)
                        )
                    result = await connection.execute(control_statement.values(**updates))
                    if updates.get("target_triggered") is True and result.rowcount != 1:
                        raise PaperExitAlreadyTriggeredError(
                            "Target partial exit was already claimed by another management pass."
                        )

        output_values = {key: value for key, value in order_values.items() if key != "metadata_json"}
        output_values["metadata"] = order_metadata
        return PaperOrderResponse.model_validate(output_values), True

    @staticmethod
    def _order_model(row: dict) -> PaperOrderResponse:
        values = dict(row)
        values["metadata"] = values.pop("metadata_json", {}) or {}
        return PaperOrderResponse.model_validate(values)




    async def claim_scheduler_job(
        self,
        *,
        job_name: str,
        now_ms: int,
        interval_ms: int,
        stale_timeout_ms: int | None = None,
        allow_running_recovery: bool = False,
    ) -> bool:
        """Persistently claim a job, with optional recovery for abandoned work.

        allow_running_recovery is reserved for a manual run after this caller
        has acquired the exclusive shared worker lease. It reclaims a stranded
        running row left behind by a process restart without waiting for the
        background scheduler's longer stale timeout.
        """
        if (
            not job_name or len(job_name) > 64 or interval_ms < 1_000
            or (stale_timeout_ms is not None and stale_timeout_ms < 1_000)
        ):
            raise ValueError("Scheduled job name and interval are invalid.")
        async with self.engine.begin() as connection:
            await self._insert_if_absent(
                connection,
                paper_scheduler_jobs,
                {
                    "job_name": job_name,
                    "last_started_at_ms": 0,
                    "last_completed_at_ms": None,
                    "last_success_at_ms": None,
                    "last_state": "never_run",
                    "last_error": None,
                },
                ["job_name"],
            )
            row = (await connection.execute(
                select(paper_scheduler_jobs).where(
                    paper_scheduler_jobs.c.job_name == job_name,
                ).with_for_update()
            )).mappings().one()
            last_started = int(row["last_started_at_ms"] or 0)
            last_completed = row["last_completed_at_ms"]
            was_started_after_last_completion = (
                last_completed is None or int(last_completed) < last_started
            )
            interrupted = row["last_state"] == "interrupted"
            running_unfinished = (
                row["last_state"] == "running" and was_started_after_last_completion
            )
            manual_recovery = allow_running_recovery and running_unfinished
            abandoned = (
                running_unfinished
                and now_ms >= last_started
                and now_ms - last_started >= (
                    stale_timeout_ms
                    if stale_timeout_ms is not None
                    else STALE_SCHEDULER_JOB_TIMEOUT_MS
                )
            )
            if now_ms < last_started or (
                now_ms - last_started < interval_ms
                and not abandoned
                and not interrupted
                and not manual_recovery
            ):
                return False
            result = await connection.execute(
                update(paper_scheduler_jobs).where(
                    paper_scheduler_jobs.c.job_name == job_name,
                    paper_scheduler_jobs.c.last_started_at_ms == last_started,
                ).values(
                    last_started_at_ms=now_ms,
                    last_state="running",
                    last_error=(
                        "reclaimed interrupted job after scheduler shutdown"
                        if interrupted else
                        "reclaimed running job after exclusive manual-run lease"
                        if manual_recovery else
                        "reclaimed abandoned running job after stale timeout"
                        if abandoned else None
                    ),
                )
            )
        return result.rowcount == 1

    async def complete_scheduler_job(
        self,
        *,
        job_name: str,
        now_ms: int,
        success: bool,
        state: str,
        error: str | None = None,
    ) -> None:
        async with self.engine.begin() as connection:
            await connection.execute(
                update(paper_scheduler_jobs)
                .where(paper_scheduler_jobs.c.job_name == job_name)
                .values(
                    last_completed_at_ms=now_ms,
                    last_success_at_ms=(
                        now_ms if success else paper_scheduler_jobs.c.last_success_at_ms
                    ),
                    last_state=state[:32],
                    last_error=error[:240] if error else None,
                )
            )

    async def record_auto_entry_decision(self, response) -> str:
        """Persist bounded decision evidence without raw provider errors or credentials."""
        audit_id = uuid4().hex

        gemini_items = []
        for item in response.gemini_assessments[:200]:
            if not isinstance(item, dict):
                continue
            allowed = (
                "pair", "market_bias", "trend_state", "momentum_state",
                "volatility_risk", "liquidity_risk", "news_risk", "abstain",
                "model_used", "fallback_used",
                "primary_error_type", "primary_http_status_code",
            )
            safe_item = {key: item[key] for key in allowed if key in item}
            if "thesis" in item:
                safe_item["thesis"] = str(item["thesis"])[:1200]
            if "observations" in item:
                safe_item["observations"] = [
                    str(value)[:400] for value in item["observations"][:8]
                ]
            for key in ("risk_flags", "data_gaps"):
                if key in item:
                    safe_item[key] = [
                        str(value)[:160] for value in item[key][:20]
                    ]
            gemini_items.append(safe_item)

        python_items = []
        for item in response.python_validations[:200]:
            if not isinstance(item, dict):
                continue
            safe_item = {}
            for key in ("pair", "state", "news_guard_state", "error_type"):
                if key in item:
                    safe_item[key] = str(item[key])[:120]
            for key in ("passing_strategies", "rejection_reasons"):
                if key in item:
                    safe_item[key] = [
                        str(value)[:200] for value in item[key][:40]
                    ]
            python_items.append(safe_item)

        execution_summary = None
        execution = response.paper_execution
        if execution is not None:
            risk = getattr(execution, "risk_evaluation", None)
            order = getattr(execution, "order", None)
            paper_order_id = (
                str(order.order_id)[:64] if order is not None else None
            )
            paper_fill_id = None
            if paper_order_id:
                async with self.engine.connect() as connection:
                    paper_fill_id = await connection.scalar(
                        select(paper_fills.c.fill_id)
                        .where(paper_fills.c.order_id == paper_order_id)
                        .limit(1)
                    )
            execution_summary = {
                "state": str(execution.state)[:32],
                "pair": str(execution.pair)[:40],
                "strategy": str(execution.strategy)[:40],
                "paper_order_id": paper_order_id,
                "paper_fill_id": (
                    str(paper_fill_id)[:64] if paper_fill_id is not None else None
                ),
                "rejection_reasons": [
                    str(value)[:200]
                    for value in execution.rejection_reasons[:40]
                ],
                "risk_state": (
                    str(risk.state)[:32] if risk is not None else None
                ),
                "risk_summary_json": ({
                    "rejection_reasons": [
                        str(value)[:200] for value in risk.rejection_reasons[:40]
                    ],
                    "estimated_round_trip_cost_bps": str(risk.estimated_round_trip_cost_bps),
                    "risk_budget_jpy": str(risk.risk_budget_jpy),
                    "daily_loss_remaining_jpy": str(risk.daily_loss_remaining_jpy),
                    "maximum_position_notional_jpy": str(risk.maximum_position_notional_jpy),
                    "approved_notional_jpy": str(risk.approved_notional_jpy),
                    "estimated_stop_loss_including_costs_jpy": str(
                        risk.estimated_stop_loss_including_costs_jpy
                    ),
                    "estimated_total_cost_jpy": str(risk.estimated_total_cost_jpy),
                    "estimated_risk_pct_of_equity": str(risk.estimated_risk_pct_of_equity),
                    "gross_reward_risk_ratio": (
                        str(risk.gross_reward_risk_ratio)
                        if risk.gross_reward_risk_ratio is not None else None
                    ),
                } if risk is not None else None),
            }

        values = {
            "audit_id": audit_id,
            "generated_at_ms": int(response.generated_at_ms),
            "state": str(response.state)[:32],
            "scanner_eligible_pairs": int(response.scanner_eligible_pairs),
            "pairs_evaluated": int(response.pairs_evaluated),
            "selected_pair": (
                str(response.selected_pair)[:40]
                if response.selected_pair is not None else None
            ),
            "selected_strategy": (
                str(response.selected_strategy)[:40]
                if response.selected_strategy is not None else None
            ),
            "selection_status": (
                str(response.selection_status)[:32]
                if response.selection_status is not None else None
            ),
            "gemini_assessments_json": gemini_items,
            "python_validations_json": python_items,
            "rejection_reasons_json": [
                str(value)[:240] for value in response.rejection_reasons[:400]
            ],
            "execution_summary_json": execution_summary,
        }
        # Compact list projection: retain only fields needed for filtering and
        # status badges. Full thesis, observations, and detailed execution/risk
        # evidence remain exclusively in the canonical audit columns.
        pair_summaries = {}
        for item in gemini_items:
            pair = str(item.get("pair", "")).strip().lower()
            if pair:
                pair_summaries.setdefault(pair, {})["ai"] = {
                    key: item[key]
                    for key in (
                        "market_bias", "trend_state", "momentum_state",
                        "volatility_risk", "liquidity_risk", "news_risk",
                        "abstain", "model_used", "fallback_used",
                    )
                    if key in item
                }
        for item in python_items:
            pair = str(item.get("pair", "")).strip().lower()
            if pair:
                pair_summaries.setdefault(pair, {})["python"] = {
                    key: item[key]
                    for key in (
                        "state", "news_guard_state", "error_type",
                        "passing_strategies", "rejection_reasons",
                    )
                    if key in item
                }
        for reason in values["rejection_reasons_json"]:
            pair = self._pair_from_decision_reason(reason)
            if pair:
                pair_summaries.setdefault(pair, {}).setdefault(
                    "rejection_reasons", []
                ).append(reason)
        values["decision_summary_json"] = {
            "version": 1,
            "pairs": [
                {"pair": pair, **summary}
                for pair, summary in sorted(pair_summaries.items())
            ],
            "rejection_reasons": values["rejection_reasons_json"][:40],
            "execution": ({
                "state": execution_summary.get("state"),
                "pair": execution_summary.get("pair"),
                "strategy": execution_summary.get("strategy"),
            } if execution_summary else None),
        }
        shadow_rows = []
        horizon_ms = {
            "1h": 60 * 60 * 1000,
            "4h": 4 * 60 * 60 * 1000,
            "24h": 24 * 60 * 60 * 1000,
        }
        allowed_stages = {"provider", "gemini", "python", "walk_forward", "execution"}
        for item in getattr(response, "shadow_candidates", [])[:200]:
            if not isinstance(item, dict):
                continue
            pair = str(item.get("pair", "")).strip().lower()[:40]
            pair_parts = pair.split("_")
            if (
                len(pair_parts) != 2
                or not all(part.isalnum() for part in pair_parts)
                or not pair.replace("_", "").isalnum()
            ):
                continue
            stage = str(item.get("blocked_stage", "")).strip().lower()
            if stage not in allowed_stages:
                continue
            try:
                entry_price = Decimal(str(item.get("entry_price_jpy")))
                fee_bps = Decimal(str(item.get("fee_bps_per_side", "0")))
                slippage_bps = Decimal(str(item.get("slippage_bps_per_side", "0")))
                spread_bps = Decimal(str(item.get("spread_cost_bps", "0")))
                reference_notional = Decimal(str(item.get("reference_notional_jpy", "10000")))
            except (InvalidOperation, TypeError, ValueError):
                continue
            if (
                not entry_price.is_finite() or entry_price <= 0
                or not fee_bps.is_finite() or fee_bps < 0 or fee_bps > 1000
                or not slippage_bps.is_finite() or slippage_bps < 0 or slippage_bps > 1000
                or not spread_bps.is_finite() or spread_bps < 0 or spread_bps > 1000
                or not reference_notional.is_finite()
                or reference_notional <= 0 or reference_notional > Decimal("1000000")
            ):
                continue
            created_at_ms = int(response.generated_at_ms)
            horizon_results = {
                key: {
                    "status": "pending",
                    "target_at_ms": created_at_ms + offset,
                }
                for key, offset in horizon_ms.items()
            }
            reasons = item.get("rejection_reasons", [])
            if not isinstance(reasons, list):
                reasons = []
            shadow_rows.append({
                "shadow_id": uuid4().hex,
                "audit_id": audit_id,
                "generated_at_ms": created_at_ms,
                "pair": pair,
                "strategy": (
                    str(item.get("strategy"))[:40]
                    if item.get("strategy") is not None else None
                ),
                "blocked_stage": stage,
                "rejection_reasons_json": [
                    str(value)[:200] for value in reasons[:20]
                ],
                "entry_price_jpy": entry_price,
                "entry_price_source": (
                    "best_ask" if item.get("entry_price_source") == "best_ask"
                    else "last"
                ),
                "fee_bps_per_side": fee_bps,
                "slippage_bps_per_side": slippage_bps,
                "spread_cost_bps": spread_bps,
                "reference_notional_jpy": reference_notional,
                "horizon_results_json": horizon_results,
                "all_horizons_resolved": False,
                "created_at_ms": created_at_ms,
                "updated_at_ms": created_at_ms,
            })

        async with self.engine.begin() as connection:
            await connection.execute(
                paper_entry_decision_audits.insert().values(**values)
            )
            if shadow_rows:
                await connection.execute(
                    paper_shadow_trade_outcomes.insert(), shadow_rows
                )
        return audit_id

    async def list_pending_shadow_trades(self, *, limit: int = 250) -> list[dict]:
        """Return bounded shadow trades with at least one unresolved horizon."""
        if not 1 <= limit <= 1000:
            raise ValueError("Shadow-trade limit must be between 1 and 1000.")
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(paper_shadow_trade_outcomes)
                .where(paper_shadow_trade_outcomes.c.all_horizons_resolved.is_(False))
                .order_by(
                    paper_shadow_trade_outcomes.c.generated_at_ms.asc(),
                    paper_shadow_trade_outcomes.c.shadow_id.asc(),
                )
                .limit(limit)
            )).mappings().all()
        return [dict(row) for row in rows]

    async def list_due_pending_shadow_trades(
        self,
        *,
        now_ms: int,
        retry_interval_ms: int = 60_000,
        limit: int = 250,
    ) -> list[dict]:
        """Return due unresolved horizons in a fair, bounded per-pair batch.

        Rows are eligible only when at least one unresolved horizon has reached
        its target time and has not been checked within the retry interval. The
        row-number ordering interleaves pairs so a large backlog in a few pairs
        cannot permanently exclude smaller pairs from the bounded batch.
        """
        if not 1 <= limit <= 1000:
            raise ValueError("Shadow-trade limit must be between 1 and 1000.")
        if retry_interval_ms < 1:
            raise ValueError("Shadow-trade retry interval must be positive.")

        table = paper_shadow_trade_outcomes
        generated_at = table.c.generated_at_ms
        horizons = table.c.horizon_results_json

        def horizon_is_due(name: str, offset_ms: int):
            status = horizons[name]["status"].as_string()
            last_checked = cast(
                horizons[name]["last_checked_at_ms"].as_string(),
                BigInteger,
            )
            return and_(
                or_(status.is_(None), status != "resolved"),
                generated_at <= int(now_ms) - offset_ms,
                or_(
                    last_checked.is_(None),
                    last_checked <= int(now_ms) - retry_interval_ms,
                ),
            )

        due_filter = and_(
            table.c.all_horizons_resolved.is_(False),
            or_(
                horizon_is_due("1h", 60 * 60 * 1000),
                horizon_is_due("4h", 4 * 60 * 60 * 1000),
                horizon_is_due("24h", 24 * 60 * 60 * 1000),
            ),
        )
        ranked = select(
            *table.c,
            func.row_number().over(
                partition_by=table.c.pair,
                order_by=(
                    table.c.generated_at_ms.asc(),
                    table.c.shadow_id.asc(),
                ),
            ).label("_pair_rank"),
        ).where(due_filter).subquery()

        columns = [ranked.c[column.name] for column in table.c]
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(*columns)
                .order_by(
                    ranked.c._pair_rank.asc(),
                    ranked.c.generated_at_ms.asc(),
                    ranked.c.shadow_id.asc(),
                )
                .limit(limit)
            )).mappings().all()
        return [dict(row) for row in rows]

    async def update_shadow_trade_horizons(
        self,
        *,
        shadow_id: str,
        horizon_results_json: dict,
        updated_at_ms: int,
    ) -> bool:
        """Persist forward-only markouts for a shadow candidate."""
        async with self.engine.begin() as connection:
            result = await connection.execute(
                update(paper_shadow_trade_outcomes)
                .where(paper_shadow_trade_outcomes.c.shadow_id == shadow_id)
                .values(
                    horizon_results_json=horizon_results_json,
                    all_horizons_resolved=all(
                        isinstance(value, dict) and value.get("status") == "resolved"
                        for value in horizon_results_json.values()
                    ),
                    updated_at_ms=int(updated_at_ms),
                )
            )
        return result.rowcount == 1

    async def get_shadow_trade_analytics(
        self,
        *,
        now_ms: int,
        sample_limit: int = 500,
    ) -> dict:
        """Aggregate shadow markouts with one combined overall/by-stage read per scope."""
        if not 1 <= sample_limit <= 2000:
            raise ValueError("Shadow analytics sample limit must be between 1 and 2000.")

        table = paper_shadow_trade_outcomes
        seven_days_ago_ms = int(now_ms) - 7 * 24 * 60 * 60 * 1000
        horizon_names = ("1h", "4h", "24h")

        def horizon_expressions(horizon: str) -> dict[str, object]:
            payload = table.c.horizon_results_json[horizon]
            status = payload["status"].as_string()
            outcome = payload["outcome"].as_string()
            net_return = cast(payload["net_return_bps"].as_string(), Numeric(38, 18))
            net_pnl = cast(payload["estimated_net_pnl_jpy"].as_string(), Numeric(38, 18))
            return {
                f"{horizon}_resolved": func.count().filter(status == "resolved"),
                f"{horizon}_profitable": func.count().filter(
                    (status == "resolved") & (outcome == "profitable")
                ),
                f"{horizon}_loss": func.count().filter(
                    (status == "resolved") & (outcome == "loss")
                ),
                f"{horizon}_breakeven": func.count().filter(
                    (status == "resolved") & (outcome == "breakeven")
                ),
                f"{horizon}_average_net_return_bps": func.avg(net_return).filter(
                    status == "resolved"
                ),
                f"{horizon}_average_net_pnl_jpy": func.avg(net_pnl).filter(
                    status == "resolved"
                ),
            }

        def format_scope(raw: dict, prefix: str) -> dict:
            horizons = {}
            for horizon in horizon_names:
                resolved = int(raw[f"{prefix}{horizon}_resolved"] or 0)
                profitable = int(raw[f"{prefix}{horizon}_profitable"] or 0)
                losses = int(raw[f"{prefix}{horizon}_loss"] or 0)
                breakeven = int(raw[f"{prefix}{horizon}_breakeven"] or 0)
                average_return = raw[f"{prefix}{horizon}_average_net_return_bps"]
                average_pnl = raw[f"{prefix}{horizon}_average_net_pnl_jpy"]
                horizons[horizon] = {
                    "resolved": resolved,
                    "profitable": profitable,
                    "loss": losses,
                    "breakeven": breakeven,
                    "win_rate_pct": (
                        round(profitable * 100.0 / resolved, 2) if resolved else None
                    ),
                    "average_net_return_bps": (
                        str(Decimal(average_return).quantize(Decimal("0.01")))
                        if average_return is not None else None
                    ),
                    "average_estimated_net_pnl_jpy": (
                        str(Decimal(average_pnl).quantize(Decimal("0.01")))
                        if average_pnl is not None else None
                    ),
                }
            return {
                "total_candidates": int(raw[f"{prefix}total_candidates"] or 0),
                "tracking_candidates": int(raw[f"{prefix}tracking_candidates"] or 0),
                "fully_resolved_candidates": int(
                    raw[f"{prefix}fully_resolved_candidates"] or 0
                ),
                "horizons": horizons,
            }

        async def aggregate_scope(connection, *, since_ms: int | None) -> dict:
            conditions = [table.c.generated_at_ms <= int(now_ms)]
            if since_ms is not None:
                conditions.append(table.c.generated_at_ms >= since_ms)

            overall_columns = [
                func.count().label("total_candidates"),
                func.count().filter(
                    table.c.all_horizons_resolved.is_(False)
                ).label("tracking_candidates"),
                func.count().filter(
                    table.c.all_horizons_resolved.is_(True)
                ).label("fully_resolved_candidates"),
            ]
            for horizon in horizon_names:
                overall_columns.extend(
                    expression.label(name)
                    for name, expression in horizon_expressions(horizon).items()
                )
            overall = (
                select(*overall_columns)
                .select_from(table)
                .where(*conditions)
                .cte("shadow_overall")
            )

            stage_columns = [
                table.c.blocked_stage.label("blocked_stage"),
                func.count().label("total_candidates"),
                func.count().filter(
                    table.c.all_horizons_resolved.is_(False)
                ).label("tracking_candidates"),
            ]
            for horizon in horizon_names:
                expressions = horizon_expressions(horizon)
                stage_columns.extend([
                    expressions[f"{horizon}_resolved"].label(f"{horizon}_resolved"),
                    expressions[f"{horizon}_profitable"].label(f"{horizon}_profitable"),
                    expressions[f"{horizon}_loss"].label(f"{horizon}_loss"),
                ])
            stages = (
                select(*stage_columns)
                .select_from(table)
                .where(*conditions)
                .group_by(table.c.blocked_stage)
                .cte("shadow_stages")
            )

            combined_columns = [
                overall.c.total_candidates.label("overall_total_candidates"),
                overall.c.tracking_candidates.label("overall_tracking_candidates"),
                overall.c.fully_resolved_candidates.label(
                    "overall_fully_resolved_candidates"
                ),
                stages.c.blocked_stage.label("stage_blocked_stage"),
                stages.c.total_candidates.label("stage_total_candidates"),
                stages.c.tracking_candidates.label("stage_tracking_candidates"),
            ]
            for horizon in horizon_names:
                for metric in (
                    "resolved", "profitable", "loss", "breakeven",
                    "average_net_return_bps", "average_net_pnl_jpy",
                ):
                    if metric in ("breakeven", "average_net_return_bps", "average_net_pnl_jpy"):
                        combined_columns.append(
                            getattr(overall.c, f"{horizon}_{metric}").label(
                                f"overall_{horizon}_{metric}"
                            )
                        )
                    else:
                        combined_columns.append(
                            getattr(overall.c, f"{horizon}_{metric}").label(
                                f"overall_{horizon}_{metric}"
                            )
                        )
                for metric in ("resolved", "profitable", "loss"):
                    combined_columns.append(
                        getattr(stages.c, f"{horizon}_{metric}").label(
                            f"stage_{horizon}_{metric}"
                        )
                    )

            rows = (await connection.execute(
                select(*combined_columns)
                .select_from(overall.outerjoin(stages, true()))
                .order_by(
                    stages.c.total_candidates.desc(),
                    stages.c.blocked_stage.asc(),
                )
            )).mappings().all()

            first = dict(rows[0])
            all_time_or_period = format_scope(first, "overall_")
            by_stage = []
            for row in rows:
                stage = dict(row)
                if stage["stage_total_candidates"] is None:
                    continue
                horizons = {}
                for horizon in horizon_names:
                    resolved = int(stage[f"stage_{horizon}_resolved"] or 0)
                    profitable = int(stage[f"stage_{horizon}_profitable"] or 0)
                    horizons[horizon] = {
                        "resolved": resolved,
                        "profitable": profitable,
                        "loss": int(stage[f"stage_{horizon}_loss"] or 0),
                        "win_rate_pct": (
                            round(profitable * 100.0 / resolved, 2)
                            if resolved else None
                        ),
                    }
                by_stage.append({
                    "blocked_stage": str(stage["stage_blocked_stage"]),
                    "total_candidates": int(stage["stage_total_candidates"]),
                    "tracking_candidates": int(stage["stage_tracking_candidates"] or 0),
                    "horizons": horizons,
                })
            return {**all_time_or_period, "by_stage": by_stage}

        async with self.engine.connect() as connection:
            all_time = await aggregate_scope(connection, since_ms=None)
            last_7d = await aggregate_scope(
                connection,
                since_ms=seven_days_ago_ms,
            )
            sampled_rows = (await connection.execute(
                select(
                    table.c.blocked_stage,
                    table.c.pair,
                    table.c.rejection_reasons_json,
                    table.c.generated_at_ms,
                )
                .where(table.c.generated_at_ms <= int(now_ms))
                .order_by(
                    table.c.generated_at_ms.desc(),
                    table.c.shadow_id.desc(),
                )
                .limit(sample_limit)
            )).mappings().all()

        reason_counts: dict[tuple[str, str], int] = {}
        pair_counts: dict[tuple[str, str], int] = {}
        for row in sampled_rows:
            stage = str(row["blocked_stage"])
            pair = str(row["pair"])
            pair_counts[(stage, pair)] = pair_counts.get((stage, pair), 0) + 1
            reasons = row["rejection_reasons_json"] or []
            if not isinstance(reasons, list):
                continue
            for reason in reasons[:20]:
                normalized = str(reason).strip()[:200]
                if normalized:
                    key = (stage, normalized)
                    reason_counts[key] = reason_counts.get(key, 0) + 1

        sampled_reasons = [
            {"blocked_stage": stage, "reason": reason, "count": count}
            for (stage, reason), count in sorted(
                reason_counts.items(),
                key=lambda item: (-item[1], item[0][0], item[0][1]),
            )[:20]
        ]
        sampled_pairs = [
            {"blocked_stage": stage, "pair": pair, "count": count}
            for (stage, pair), count in sorted(
                pair_counts.items(),
                key=lambda item: (-item[1], item[0][0], item[0][1]),
            )[:20]
        ]
        total = all_time["total_candidates"]
        sampled = len(sampled_rows)
        return {
            "generated_at_ms": int(now_ms),
            "method": "database_aggregates_plus_bounded_recent_reason_sample",
            "all_time": all_time,
            "last_7d": last_7d,
            "reason_sample": {
                "limit": sample_limit,
                "sampled_candidates": sampled,
                "total_candidates": total,
                "complete": sampled == total,
                "top_reasons": sampled_reasons,
                "top_pairs": sampled_pairs,
            },
            "interpretation_note": (
                "Win rate uses resolved hypothetical net markouts only, after stored fee, "
                "slippage and spread assumptions. It is not a live-fill win rate or a profit guarantee."
            ),
        }

    async def list_recent_shadow_trades(self, *, limit: int = 100) -> list[dict]:
        """Return newest shadow trade scenarios for the authenticated dashboard."""
        if not 1 <= limit <= 500:
            raise ValueError("Shadow-trade limit must be between 1 and 500.")
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(
                    paper_shadow_trade_outcomes.c.shadow_id,
                    paper_shadow_trade_outcomes.c.audit_id,
                    paper_shadow_trade_outcomes.c.generated_at_ms,
                    paper_shadow_trade_outcomes.c.pair,
                    paper_shadow_trade_outcomes.c.strategy,
                    paper_shadow_trade_outcomes.c.blocked_stage,
                    paper_shadow_trade_outcomes.c.rejection_reasons_json,
                    paper_shadow_trade_outcomes.c.entry_price_jpy,
                    paper_shadow_trade_outcomes.c.horizon_results_json,
                )
                .order_by(
                    paper_shadow_trade_outcomes.c.generated_at_ms.desc(),
                    paper_shadow_trade_outcomes.c.shadow_id.desc(),
                )
                .limit(limit)
            )).mappings().all()
        return [dict(row) for row in rows]

    async def list_auto_entry_decision_page(
        self,
        *,
        limit: int = 20,
        before_generated_at_ms: int | None = None,
        before_audit_id: str | None = None,
    ) -> dict:
        """Return one stable, newest-first keyset page of private decision audits."""
        if not 1 <= limit <= 100:
            raise ValueError("Decision audit page limit must be between 1 and 100.")
        if (before_generated_at_ms is None) != (before_audit_id is None):
            raise ValueError("Both decision audit cursor fields must be supplied together.")
        if before_audit_id is not None and (
            len(before_audit_id) != 32
            or any(char not in "0123456789abcdef" for char in before_audit_id)
        ):
            raise ValueError("Decision audit cursor ID must be a 32-character lowercase hex ID.")

        audit_table = paper_entry_decision_audits
        conditions = []
        if before_generated_at_ms is not None and before_audit_id is not None:
            conditions.append(or_(
                audit_table.c.generated_at_ms < before_generated_at_ms,
                (audit_table.c.generated_at_ms == before_generated_at_ms)
                & (audit_table.c.audit_id < before_audit_id),
            ))

        list_columns = [
            audit_table.c.audit_id,
            audit_table.c.generated_at_ms,
            audit_table.c.state,
            audit_table.c.scanner_eligible_pairs,
            audit_table.c.pairs_evaluated,
            audit_table.c.selected_pair,
            audit_table.c.selected_strategy,
            audit_table.c.selection_status,
            audit_table.c.decision_summary_json,
        ]
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(*list_columns)
                .where(*conditions)
                .order_by(
                    audit_table.c.generated_at_ms.desc(),
                    audit_table.c.audit_id.desc(),
                )
                .limit(limit + 1)
            )).mappings().all()

            # Legacy rows have no projection. Fetch verbose evidence only for
            # those IDs on this page, then derive an in-memory compact view.
            legacy_ids = [
                str(row["audit_id"])
                for row in rows
                if row["decision_summary_json"] is None
            ]
            legacy_rows = {}
            if legacy_ids:
                legacy_result = (await connection.execute(
                    select(audit_table).where(audit_table.c.audit_id.in_(legacy_ids))
                )).mappings().all()
                legacy_rows = {
                    str(row["audit_id"]): dict(row) for row in legacy_result
                }

        has_more = len(rows) > limit
        decisions = []
        for item in rows[:limit]:
            row = dict(item)
            summary = row.pop("decision_summary_json")
            if summary is None:
                summary = self._build_legacy_decision_summary(
                    legacy_rows.get(str(row["audit_id"]), {})
                )
            row["decision_summary_json"] = summary
            row["gemini_assessments_json"] = [
                {"pair": pair["pair"], **pair.get("ai", {})}
                for pair in summary.get("pairs", [])
                if pair.get("ai") is not None
            ]
            row["python_validations_json"] = [
                {"pair": pair["pair"], **pair.get("python", {})}
                for pair in summary.get("pairs", [])
                if pair.get("python") is not None
            ]
            row["rejection_reasons_json"] = summary.get("rejection_reasons", [])
            execution = summary.get("execution")
            row["execution_summary_json"] = dict(execution) if execution else None
            decisions.append(row)

        next_cursor = None
        if has_more and decisions:
            last = decisions[-1]
            next_cursor = {
                "generated_at_ms": int(last["generated_at_ms"]),
                "audit_id": str(last["audit_id"]),
            }
        return {
            "decisions": decisions,
            "has_more": has_more,
            "next_cursor": next_cursor,
        }

    @staticmethod
    def _build_legacy_decision_summary(row: dict) -> dict:
        """Derive the compact list projection for a pre-migration audit row."""
        pairs = {}
        for item in row.get("gemini_assessments_json") or []:
            if not isinstance(item, dict):
                continue
            pair = str(item.get("pair", "")).strip().lower()
            if not pair:
                continue
            pairs.setdefault(pair, {})["ai"] = {
                key: item[key]
                for key in (
                    "market_bias", "trend_state", "momentum_state",
                    "volatility_risk", "liquidity_risk", "news_risk",
                    "abstain", "model_used", "fallback_used",
                )
                if key in item
            }
        for item in row.get("python_validations_json") or []:
            if not isinstance(item, dict):
                continue
            pair = str(item.get("pair", "")).strip().lower()
            if not pair:
                continue
            pairs.setdefault(pair, {})["python"] = {
                key: item[key]
                for key in (
                    "state", "news_guard_state", "error_type",
                    "passing_strategies", "rejection_reasons",
                )
                if key in item
            }
        reasons = list(row.get("rejection_reasons_json") or [])
        for reason in reasons:
            pair = SQLAlchemyPaperLedgerRepository._pair_from_decision_reason(reason)
            if pair:
                pairs.setdefault(pair, {}).setdefault("rejection_reasons", []).append(reason)
        execution = row.get("execution_summary_json")
        return {
            "version": 1,
            "pairs": [
                {"pair": pair, **summary}
                for pair, summary in sorted(pairs.items())
            ],
            "rejection_reasons": reasons[:40],
            "execution": ({
                "state": execution.get("state"),
                "pair": execution.get("pair"),
                "strategy": execution.get("strategy"),
            } if isinstance(execution, dict) else None),
        }

    @staticmethod
    def _pair_from_decision_reason(reason: str) -> str | None:
        """Extract a normalized pair suffix from a bounded decision reason."""
        for candidate in str(reason).strip().lower().split(":"):
            candidate = candidate.strip()
            parts = candidate.split("_")
            if (
                len(parts) == 2
                and all(part.isalnum() for part in parts)
                and candidate.replace("_", "").isalnum()
            ):
                return candidate
        return None

    async def get_auto_entry_decision_detail(self, audit_id: str) -> dict | None:
        """Return the complete private evidence for one decision audit."""
        if (
            len(audit_id) != 32
            or any(char not in "0123456789abcdef" for char in audit_id)
        ):
            raise ValueError("Decision audit ID must be a 32-character lowercase hex ID.")
        async with self.engine.connect() as connection:
            row = (await connection.execute(
                select(paper_entry_decision_audits).where(
                    paper_entry_decision_audits.c.audit_id == audit_id
                ).limit(1)
            )).mappings().first()
        return dict(row) if row is not None else None

    async def list_recent_auto_entry_decisions(self, *, limit: int = 50) -> list[dict]:
        """Read the newest private paper-entry decision audits."""
        if not 1 <= limit <= 500:
            raise ValueError("Decision audit limit must be between 1 and 500.")
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(paper_entry_decision_audits)
                .order_by(
                    paper_entry_decision_audits.c.generated_at_ms.desc(),
                    paper_entry_decision_audits.c.audit_id.desc(),
                )
                .limit(limit)
            )).mappings().all()
        return [dict(row) for row in rows]

    async def get_auto_entry_decision_analytics(
        self,
        *,
        now_ms: int,
        timezone_name: str = "Asia/Tokyo",
        sample_limit: int = 500,
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> dict:
        """Return bounded decision analytics for all-time and local-day periods.

        Aggregate counts are computed for both periods in shared SQL statements.
        The newest all-time sample also contains every row needed for the local-day
        sample: if today's population exceeds the limit, its newest rows are the
        all-time newest rows; otherwise all today's rows fit in that sample.
        Rejection/model details remain explicitly sample-bounded.
        """
        if not 1 <= sample_limit <= 500:
            raise ValueError("Decision analytics sample limit must be between 1 and 500.")
        try:
            zone = ZoneInfo(timezone_name)
        except Exception as exc:
            raise ValueError("Decision analytics timezone is invalid.") from exc

        now_local = datetime.fromtimestamp(now_ms / 1000, zone)
        day_start = datetime.combine(
            now_local.date(), datetime_time.min, tzinfo=zone
        )
        day_start_ms = int(day_start.timestamp() * 1000)
        audit_table = paper_entry_decision_audits
        generated_at = audit_table.c.generated_at_ms
        all_time_conditions = [generated_at <= now_ms]
        today_condition = (generated_at >= day_start_ms) & (generated_at <= now_ms)
        order_id_expression = audit_table.c.execution_summary_json["paper_order_id"].as_string()
        fill_id_expression = audit_table.c.execution_summary_json["paper_fill_id"].as_string()

        async with self.engine.connect() as connection:
            period_totals = (await connection.execute(
                select(
                    func.count().label("all_time_count"),
                    func.count(case((today_condition, 1))).label("today_count"),
                )
                .select_from(audit_table)
                .where(*all_time_conditions)
            )).one()
            total_all_time = int(period_totals.all_time_count)
            total_today = int(period_totals.today_count)

            state_rows = (await connection.execute(
                select(
                    audit_table.c.state,
                    func.count().label("all_time_count"),
                    func.count(case((today_condition, 1))).label("today_count"),
                )
                .where(*all_time_conditions)
                .group_by(audit_table.c.state)
            )).all()

            strategy_rows = (await connection.execute(
                select(
                    audit_table.c.selected_strategy,
                    func.count().label("all_time_count"),
                    func.count(case((today_condition, 1))).label("today_count"),
                )
                .where(
                    *all_time_conditions,
                    audit_table.c.selected_strategy.is_not(None),
                )
                .group_by(audit_table.c.selected_strategy)
                .order_by(audit_table.c.selected_strategy.asc())
            )).all()

            linked_counts = (await connection.execute(
                select(
                    func.count(case((order_id_expression.is_not(None), 1))).label(
                        "all_time_orders"
                    ),
                    func.count(case((
                        today_condition & order_id_expression.is_not(None), 1
                    ))).label("today_orders"),
                    func.count(case((fill_id_expression.is_not(None), 1))).label(
                        "all_time_fills"
                    ),
                    func.count(case((
                        today_condition & fill_id_expression.is_not(None), 1
                    ))).label("today_fills"),
                )
                .select_from(audit_table)
                .where(*all_time_conditions)
            )).one()

            totals = (await connection.execute(
                select(
                    func.coalesce(
                        func.sum(audit_table.c.scanner_eligible_pairs), 0
                    ).label("all_time_eligible"),
                    func.coalesce(
                        func.sum(case((
                            today_condition, audit_table.c.scanner_eligible_pairs
                        ), else_=0)), 0
                    ).label("today_eligible"),
                    func.coalesce(
                        func.sum(audit_table.c.pairs_evaluated), 0
                    ).label("all_time_evaluated"),
                    func.coalesce(
                        func.sum(case((
                            today_condition, audit_table.c.pairs_evaluated
                        ), else_=0)), 0
                    ).label("today_evaluated"),
                )
                .select_from(audit_table)
                .where(*all_time_conditions)
            )).one()

            sampled_rows = (await connection.execute(
                select(
                    audit_table.c.rejection_reasons_json,
                    audit_table.c.gemini_assessments_json,
                    generated_at,
                )
                .where(*all_time_conditions)
                .order_by(
                    generated_at.desc(),
                    audit_table.c.audit_id.desc(),
                )
                .limit(sample_limit)
            )).mappings().all()

        state_counts = {
            str(row.state): int(row.all_time_count)
            for row in state_rows if row.all_time_count
        }
        today_state_counts = {
            str(row.state): int(row.today_count)
            for row in state_rows if row.today_count
        }
        strategy_counts = {
            str(row.selected_strategy): int(row.all_time_count)
            for row in strategy_rows if row.all_time_count
        }
        today_strategy_counts = {
            str(row.selected_strategy): int(row.today_count)
            for row in strategy_rows if row.today_count
        }

        def summarize_sample(rows: list[dict], total_decisions: int) -> dict:
            reason_counts: dict[str, int] = {}
            gemini_model_assessment_counts: dict[str, int] = {}
            gemini_decisions_with_model_metadata = 0
            gemini_primary_model_decisions_count = 0
            gemini_fallback_used_decisions_count = 0
            for row in rows:
                reasons = row["rejection_reasons_json"] or []
                if isinstance(reasons, list):
                    for reason in reasons:
                        normalized = str(reason).strip()[:240]
                        if normalized:
                            reason_counts[normalized] = reason_counts.get(normalized, 0) + 1

                assessments = row["gemini_assessments_json"] or []
                if not isinstance(assessments, list):
                    continue
                metadata_items = []
                for item in assessments[:3]:
                    if not isinstance(item, dict):
                        continue
                    model_name = item.get("model_used")
                    fallback_used = item.get("fallback_used")
                    if not isinstance(model_name, str) or not model_name.strip():
                        continue
                    normalized_model = model_name.strip()[:100]
                    gemini_model_assessment_counts[normalized_model] = (
                        gemini_model_assessment_counts.get(normalized_model, 0) + 1
                    )
                    metadata_items.append(fallback_used)
                if metadata_items:
                    gemini_decisions_with_model_metadata += 1
                    if any(value is False for value in metadata_items):
                        gemini_primary_model_decisions_count += 1
                    if any(value is True for value in metadata_items):
                        gemini_fallback_used_decisions_count += 1

            sampled_decisions = len(rows)
            reason_rows = [
                {"reason": reason, "count": count}
                for reason, count in sorted(
                    reason_counts.items(),
                    key=lambda item: (-item[1], item[0]),
                )[:20]
            ]
            return {
                "total_decisions": total_decisions,
                "state_counts": {},
                "no_trade_count": 0,
                "no_trade_rate_pct": Decimal("0"),
                "filled_decisions_count": 0,
                "order_linked_decisions_count": 0,
                "fill_linked_decisions_count": 0,
                "unlinked_filled_decisions_count": 0,
                "selected_strategy_counts": {},
                "scanner_eligible_pair_evaluations": 0,
                "evaluated_pair_total": 0,
                "rejection_reason_counts": reason_rows,
                "rejection_reason_sample_limit": sample_limit,
                "rejection_reason_sampled_decisions": sampled_decisions,
                "rejection_reason_counts_complete": sampled_decisions == total_decisions,
                "gemini_model_assessment_counts": dict(sorted(gemini_model_assessment_counts.items())),
                "gemini_decisions_with_model_metadata": gemini_decisions_with_model_metadata,
                "gemini_primary_model_decisions_count": gemini_primary_model_decisions_count,
                "gemini_fallback_used_decisions_count": gemini_fallback_used_decisions_count,
                "gemini_fallback_decision_rate_pct": (
                    Decimal(gemini_fallback_used_decisions_count) * Decimal("100")
                    / Decimal(gemini_decisions_with_model_metadata)
                    if gemini_decisions_with_model_metadata else None
                ),
                "gemini_model_usage_sample_limit": sample_limit,
                "gemini_model_usage_sampled_decisions": sampled_decisions,
                "gemini_model_usage_counts_complete": sampled_decisions == total_decisions,
            }

        all_time_sample = summarize_sample(sampled_rows, total_all_time)
        today_rows = [
            row for row in sampled_rows
            if int(row["generated_at_ms"]) >= day_start_ms
        ]
        today_sample = summarize_sample(today_rows, total_today)

        for summary, states, strategies, period_linked_orders, period_linked_fills, eligible, evaluated in (
            (
                all_time_sample, state_counts, strategy_counts,
                int(linked_counts.all_time_orders), int(linked_counts.all_time_fills),
                int(totals.all_time_eligible or 0), int(totals.all_time_evaluated or 0),
            ),
            (
                today_sample, today_state_counts, today_strategy_counts,
                int(linked_counts.today_orders), int(linked_counts.today_fills),
                int(totals.today_eligible or 0), int(totals.today_evaluated or 0),
            ),
        ):
            no_trade_count = states.get("no_trade", 0)
            filled_count = states.get("filled", 0)
            summary.update({
                "state_counts": states,
                "no_trade_count": no_trade_count,
                "no_trade_rate_pct": (
                    Decimal(no_trade_count) * Decimal("100") / Decimal(summary["total_decisions"])
                    if summary["total_decisions"] else Decimal("0")
                ),
                "filled_decisions_count": filled_count,
                "order_linked_decisions_count": period_linked_orders,
                "fill_linked_decisions_count": period_linked_fills,
                "unlinked_filled_decisions_count": max(0, filled_count - period_linked_orders),
                "fill_conversion_rate_pct": (
                    Decimal(period_linked_orders) * Decimal("100")
                    / Decimal(summary["total_decisions"])
                    if summary["total_decisions"] else Decimal("0")
                ),
                "selected_strategy_counts": strategies,
                "scanner_eligible_pair_evaluations": eligible,
                "evaluated_pair_total": evaluated,
            })

        ledger = await self.get_performance_ledger_summary(account_id=account_id)
        return {
            "generated_at_ms": int(now_ms),
            "timezone": timezone_name,
            "local_date": now_local.date().isoformat(),
            "today_start_ms": day_start_ms,
            "all_time": all_time_sample,
            "today": today_sample,
            "realized_ledger_outcomes": {
                "attribution_scope": "account_level_only",
                "individual_decision_attribution_available": False,
                "realized_pnl_jpy": str(ledger["net_realized_pnl_jpy"]),
                "realized_exit_count": ledger["realized_exit_count"],
                "winning_exits": ledger["winning_exits"],
                "losing_exits": ledger["losing_exits"],
                "breakeven_exits": ledger["breakeven_exits"],
                "gross_profit_jpy": str(ledger["gross_profit_jpy"]),
                "gross_loss_jpy": str(ledger["gross_loss_jpy"]),
                "profit_factor": (
                    str(ledger["profit_factor"])
                    if ledger["profit_factor"] is not None else None
                ),
                "note": (
                    "Realized exits are account-level only. The current realized-exit "
                    "ledger does not retain the originating decision/order ID, so these "
                    "values are not attributed to individual decisions or strategies."
                ),
            },
        }

    async def get_scheduler_job_status(self, *, job_name: str) -> dict | None:
        async with self.engine.connect() as connection:
            row = (await connection.execute(
                select(paper_scheduler_jobs).where(
                    paper_scheduler_jobs.c.job_name == job_name,
                )
            )).mappings().first()
        return dict(row) if row is not None else None

    async def get_backfill_checkpoints(
        self,
        *,
        job_names: list[str],
    ) -> dict[str, dict]:
        """Fetch verified timestamp fingerprints for a bounded set of task keys."""
        normalized_names = list(dict.fromkeys(name for name in job_names if name))
        if not normalized_names:
            return {}
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(paper_backfill_checkpoints).where(
                    paper_backfill_checkpoints.c.job_name.in_(normalized_names),
                )
            )).mappings().all()
        return {str(row["job_name"]): dict(row) for row in rows}

    async def save_backfill_checkpoint(
        self,
        *,
        job_name: str,
        fingerprint_version: int,
        expected_count: int,
        timestamp_digest: str,
        expected_timestamps_ms: list[int],
        updated_at_ms: int,
    ) -> None:
        """Persist a verified source timestamp-set fingerprint after exact read-back."""
        normalized_timestamps = sorted({int(value) for value in expected_timestamps_ms})
        canonical = ",".join(str(value) for value in normalized_timestamps).encode("ascii")
        expected_digest = hashlib.sha256(canonical).hexdigest()
        if (
            not job_name or len(job_name) > 64
            or fingerprint_version != 1
            or expected_count < 1
            or len(normalized_timestamps) != expected_count
            or timestamp_digest != expected_digest
            or len(timestamp_digest) != 64
            or any(char not in "0123456789abcdef" for char in timestamp_digest)
        ):
            raise ValueError("Backfill checkpoint fingerprint is invalid.")
        values = {
            "job_name": job_name,
            "fingerprint_version": fingerprint_version,
            "expected_count": expected_count,
            "timestamp_digest": timestamp_digest,
            "expected_timestamps_ms": normalized_timestamps,
            "updated_at_ms": updated_at_ms,
        }
        async with self.engine.begin() as connection:
            inserted = await self._insert_if_absent(
                connection, paper_backfill_checkpoints, values, ["job_name"]
            )
            if not inserted:
                await connection.execute(
                    update(paper_backfill_checkpoints)
                    .where(paper_backfill_checkpoints.c.job_name == job_name)
                    .values(**{key: value for key, value in values.items() if key != "job_name"})
                )

    async def list_unfinished_backfill_tasks(self) -> list[dict]:
        """Return persisted unfinished candle-backfill checkpoints for recovery."""
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(paper_scheduler_jobs).where(
                    paper_scheduler_jobs.c.job_name.like("candle-bf-%"),
                    paper_scheduler_jobs.c.last_state.in_(
                        ("running", "interrupted", "partial", "error", "empty", "failed")
                    ),
                    paper_scheduler_jobs.c.last_started_at_ms > 0,
                ).order_by(
                    paper_scheduler_jobs.c.last_started_at_ms.asc(),
                    paper_scheduler_jobs.c.job_name.asc(),
                )
            )).mappings().all()
        return [dict(row) for row in rows]

    async def get_scheduler_job_statuses(
        self,
        *,
        job_names: list[str],
    ) -> dict[str, dict]:
        """Fetch multiple persisted scheduler checkpoints with one database round-trip."""
        normalized_names = list(dict.fromkeys(name for name in job_names if name))
        if not normalized_names:
            return {}
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(paper_scheduler_jobs).where(
                    paper_scheduler_jobs.c.job_name.in_(normalized_names),
                )
            )).mappings().all()
        return {
            str(row["job_name"]): dict(row)
            for row in rows
        }

    async def claim_worker_lease(
        self,
        *,
        lease_name: str,
        owner_id: str,
        now_ms: int,
        lease_duration_ms: int,
    ) -> bool:
        """Atomically claim a free/expired lease in the shared paper database."""
        if not lease_name or len(lease_name) > 64 or not owner_id or len(owner_id) > 64:
            raise ValueError("Worker lease name and owner ID must contain 1 to 64 characters.")
        if lease_duration_ms < 1_000:
            raise ValueError("Worker lease duration must be at least 1,000 milliseconds.")
        async with self.engine.begin() as connection:
            await self._insert_if_absent(
                connection,
                paper_worker_leases,
                {
                    "lease_name": lease_name,
                    "owner_id": None,
                    "lease_until_ms": 0,
                    "updated_at_ms": now_ms,
                },
                ["lease_name"],
            )
            result = await connection.execute(
                update(paper_worker_leases)
                .where(
                    paper_worker_leases.c.lease_name == lease_name,
                    or_(
                        paper_worker_leases.c.lease_until_ms <= now_ms,
                        paper_worker_leases.c.owner_id == owner_id,
                    ),
                )
                .values(
                    owner_id=owner_id,
                    lease_until_ms=now_ms + lease_duration_ms,
                    updated_at_ms=now_ms,
                )
            )
        return result.rowcount == 1

    async def renew_worker_lease(
        self,
        *,
        lease_name: str,
        owner_id: str,
        now_ms: int,
        lease_duration_ms: int,
    ) -> bool:
        """Extend a lease only while this worker still owns a non-expired lease."""
        async with self.engine.begin() as connection:
            result = await connection.execute(
                update(paper_worker_leases)
                .where(
                    paper_worker_leases.c.lease_name == lease_name,
                    paper_worker_leases.c.owner_id == owner_id,
                    paper_worker_leases.c.lease_until_ms > now_ms,
                )
                .values(
                    lease_until_ms=now_ms + lease_duration_ms,
                    updated_at_ms=now_ms,
                )
            )
        return result.rowcount == 1

    async def release_worker_lease(
        self,
        *,
        lease_name: str,
        owner_id: str,
        now_ms: int,
    ) -> bool:
        """Release a lease only if the caller is still its owner."""
        async with self.engine.begin() as connection:
            result = await connection.execute(
                update(paper_worker_leases)
                .where(
                    paper_worker_leases.c.lease_name == lease_name,
                    paper_worker_leases.c.owner_id == owner_id,
                )
                .values(owner_id=None, lease_until_ms=0, updated_at_ms=now_ms)
            )
        return result.rowcount == 1

    async def get_worker_lease(self, *, lease_name: str) -> dict | None:
        """Read shared worker lease state for health/status diagnostics."""
        async with self.engine.connect() as connection:
            row = (await connection.execute(
                select(paper_worker_leases).where(
                    paper_worker_leases.c.lease_name == lease_name,
                )
            )).mappings().first()
        return dict(row) if row is not None else None

    async def get_scheduler_status_snapshot(
        self,
        *,
        lease_name: str,
        job_name: str,
    ) -> dict[str, dict | None]:
        """Read the scheduler lease and job checkpoint in one database round-trip."""
        base_row = select(1).subquery()
        status_from = base_row.outerjoin(
            paper_worker_leases,
            paper_worker_leases.c.lease_name == lease_name,
        ).outerjoin(
            paper_scheduler_jobs,
            paper_scheduler_jobs.c.job_name == job_name,
        )
        async with self.engine.connect() as connection:
            row = (await connection.execute(
                select(
                    paper_worker_leases.c.owner_id.label("lease_owner"),
                    paper_worker_leases.c.lease_until_ms.label("lease_until_ms"),
                    paper_scheduler_jobs.c.last_started_at_ms.label("job_started_at_ms"),
                    paper_scheduler_jobs.c.last_completed_at_ms.label("job_completed_at_ms"),
                    paper_scheduler_jobs.c.last_success_at_ms.label("job_success_at_ms"),
                    paper_scheduler_jobs.c.last_state.label("job_state"),
                    paper_scheduler_jobs.c.last_error.label("job_error"),
                ).select_from(status_from)
            )).mappings().one()
        lease = None
        if row["lease_until_ms"] is not None:
            lease = {
                "owner_id": row["lease_owner"],
                "lease_until_ms": row["lease_until_ms"],
            }
        job = None
        if row["job_state"] is not None:
            job = {
                "last_started_at_ms": row["job_started_at_ms"],
                "last_completed_at_ms": row["job_completed_at_ms"],
                "last_success_at_ms": row["job_success_at_ms"],
                "last_state": row["job_state"],
                "last_error": row["job_error"],
            }
        return {"lease": lease, "job": job}

    async def get_order_by_idempotency_key(
        self,
        idempotency_key: str,
        *,
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> PaperOrderResponse | None:
        """Return an existing paper order so request retries do not reprice or refill it."""
        async with self.engine.connect() as connection:
            row = (await connection.execute(
                select(paper_orders).where(
                    paper_orders.c.account_id == account_id,
                    paper_orders.c.idempotency_key == idempotency_key,
                )
            )).mappings().first()
        return self._order_model(dict(row)) if row is not None else None

    async def get_risk_snapshot(
        self,
        *,
        mark_prices_jpy: dict[str, Decimal],
        now_ms: int,
        timezone_name: str = "Asia/Tokyo",
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> PaperPortfolioSnapshot:
        """Build risk metrics from persisted ledger state and fresh caller-supplied market marks.

        The daily risk session is anchored at the first risk evaluation on each local calendar day.
        """
        try:
            zone = ZoneInfo(timezone_name)
        except Exception as exc:
            raise ValueError("Paper risk timezone is invalid.") from exc
        session_date = datetime.fromtimestamp(now_ms / 1000, zone).date().isoformat()
        normalized_marks: dict[str, Decimal] = {}
        for pair, value in mark_prices_jpy.items():
            price = self._decimal(value, f"mark price for {pair}")
            if price <= 0:
                raise ValueError(f"Mark price for {pair} must be positive.")
            normalized_marks[pair.strip().lower()] = price

        async with self.engine.begin() as connection:
            account_position_rows = (await connection.execute(
                select(
                    paper_accounts.c.cash_balance_jpy,
                    paper_positions.c.pair,
                    paper_positions.c.quantity,
                )
                .select_from(paper_accounts.outerjoin(
                    paper_positions,
                    (paper_accounts.c.account_id == paper_positions.c.account_id)
                    & (paper_positions.c.quantity > 0),
                ))
                .where(paper_accounts.c.account_id == account_id)
                .with_for_update(of=paper_accounts)
            )).mappings().all()
            if not account_position_rows:
                raise LookupError("Paper account is not initialized.")
            cash = Decimal(account_position_rows[0]["cash_balance_jpy"])
            positions = [
                row for row in account_position_rows
                if row["pair"] is not None
            ]
            exposure = Decimal("0")
            for row in positions:
                pair = str(row["pair"]).lower()
                mark = normalized_marks.get(pair)
                if mark is None:
                    raise ValueError(f"Fresh JPY mark price is unavailable for open position {pair}.")
                exposure += Decimal(row["quantity"]) * mark
            equity = cash + exposure
            if equity <= 0:
                raise ValueError("Paper portfolio equity is not positive.")

            session_values = {
                "account_id": account_id,
                "session_date": session_date,
                "starting_equity_jpy": equity,
                "started_at_ms": now_ms,
            }
            await self._insert_if_absent(
                connection, paper_daily_risk_sessions, session_values,
                ["account_id", "session_date"],
            )
            session_row = (await connection.execute(
                select(paper_daily_risk_sessions).where(
                    paper_daily_risk_sessions.c.account_id == account_id,
                    paper_daily_risk_sessions.c.session_date == session_date,
                ).with_for_update()
            )).mappings().one()
            starting_equity = Decimal(session_row["starting_equity_jpy"])
            session_started_at = int(session_row["started_at_ms"])

            trades_today = int((await connection.execute(
                select(func.count()).select_from(paper_orders).where(
                    paper_orders.c.account_id == account_id,
                    paper_orders.c.created_at_ms >= session_started_at,
                )
            )).scalar_one())

            recent_exits = (await connection.execute(
                select(
                    paper_realized_exits.c.realized_pnl_jpy,
                    paper_realized_exits.c.timestamp_ms,
                ).where(
                    paper_realized_exits.c.account_id == account_id,
                ).order_by(
                    paper_realized_exits.c.timestamp_ms.desc(),
                    paper_realized_exits.c.exit_id.desc(),
                ).limit(100)
            )).all()

        consecutive_losses = 0
        for row in recent_exits:
            if Decimal(row.realized_pnl_jpy) < 0:
                consecutive_losses += 1
            else:
                break
        last_loss_at_ms = (
            int(recent_exits[0].timestamp_ms)
            if recent_exits and Decimal(recent_exits[0].realized_pnl_jpy) < 0
            else None
        )

        return PaperPortfolioSnapshot(
            equity_jpy=equity,
            available_cash_jpy=cash,
            current_open_exposure_jpy=exposure,
            active_positions_count=len(positions),
            day_start_equity_jpy=starting_equity,
            daily_pnl_jpy=equity - starting_equity,
            trades_today=trades_today,
            consecutive_losses=consecutive_losses,
            last_loss_at_ms=last_loss_at_ms,
            open_position_pairs=[str(row["pair"]).lower() for row in positions],
        )

    async def get_open_positions_for_valuation(
        self,
        *,
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> list[dict[str, str | Decimal]]:
        """Return only the open-position fields needed to mark paper performance."""
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(
                    paper_positions.c.pair,
                    paper_positions.c.quantity,
                    paper_positions.c.cost_basis_jpy,
                ).where(
                    paper_positions.c.account_id == account_id,
                    paper_positions.c.quantity > 0,
                ).order_by(paper_positions.c.pair.asc())
            )).mappings().all()
        return [
            {
                "pair": str(row["pair"]),
                "quantity": Decimal(row["quantity"]),
                "cost_basis_jpy": Decimal(row["cost_basis_jpy"]),
            }
            for row in rows
        ]

    async def get_open_positions_for_management(
        self,
        *,
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> list[PaperPositionResponse]:
        """Return open positions with persisted exit controls; missing controls remain inactive."""
        control_columns = {
            "stop_price_jpy": paper_position_controls.c.stop_price_jpy,
            "target_price_jpy": paper_position_controls.c.target_price_jpy,
            "trailing_stop_bps": paper_position_controls.c.trailing_stop_bps,
            "high_watermark_price_jpy": paper_position_controls.c.high_watermark_price_jpy,
            "target_triggered": paper_position_controls.c.target_triggered,
            "controls_active": paper_position_controls.c.active,
            "unit_amount": paper_position_controls.c.unit_amount,
            "minimum_amount": paper_position_controls.c.minimum_amount,
        }
        async with self.engine.connect() as connection:
            rows = (await connection.execute(
                select(
                    paper_positions,
                    paper_position_controls.c.pair.label("_control_pair"),
                    *(
                        column.label(f"_control_{name}")
                        for name, column in control_columns.items()
                    ),
                )
                .select_from(paper_positions.outerjoin(
                    paper_position_controls,
                    (paper_positions.c.account_id == paper_position_controls.c.account_id)
                    & (paper_positions.c.pair == paper_position_controls.c.pair),
                ))
                .where(
                    paper_positions.c.account_id == account_id,
                    paper_positions.c.quantity > 0,
                )
                .order_by(paper_positions.c.pair.asc())
            )).mappings().all()
        output = []
        control_names = set(control_columns)
        for row in rows:
            values = dict(row)
            has_control = values.pop("_control_pair") is not None
            for name in control_names:
                control_value = values.pop(f"_control_{name}")
                if has_control:
                    values[name] = control_value
            output.append(PaperPositionResponse.model_validate(values))
        return output

    async def update_position_high_watermark(
        self,
        *,
        pair: str,
        high_watermark_price_jpy: Decimal,
        now_ms: int,
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> Decimal:
        """Raise, never lower, the persisted high-water mark for a trailing stop."""
        normalized_pair = pair.strip().lower()
        price = self._decimal(high_watermark_price_jpy, "high watermark")
        if price <= 0:
            raise ValueError("High watermark must be positive.")
        async with self.engine.begin() as connection:
            row = (await connection.execute(
                select(paper_position_controls).where(
                    paper_position_controls.c.account_id == account_id,
                    paper_position_controls.c.pair == normalized_pair,
                    paper_position_controls.c.active.is_(True),
                ).with_for_update()
            )).mappings().first()
            if row is None:
                raise LookupError("Active paper position exit controls are unavailable.")
            current = Decimal(row["high_watermark_price_jpy"])
            highest = max(current, price)
            if highest > current:
                await connection.execute(update(paper_position_controls).where(
                    paper_position_controls.c.account_id == account_id,
                    paper_position_controls.c.pair == normalized_pair,
                    paper_position_controls.c.active.is_(True),
                ).values(high_watermark_price_jpy=highest, updated_at_ms=now_ms))
            return highest


    async def get_performance_ledger_summary(
        self,
        *,
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> dict:
        """Aggregate order, fill, fee and realized-exit metrics from persisted paper history."""
        async with self.engine.connect() as connection:
            order_counts = (
                select(
                    paper_orders.c.side.label("side"),
                    func.count().label("order_count"),
                )
                .where(paper_orders.c.account_id == account_id)
                .group_by(paper_orders.c.side)
                .cte("paper_order_counts")
            )
            account_order_rows = (await connection.execute(
                select(
                    paper_accounts.c.initial_cash_jpy,
                    paper_accounts.c.cash_balance_jpy,
                    order_counts.c.side,
                    order_counts.c.order_count,
                )
                .select_from(paper_accounts.outerjoin(order_counts, true()))
                .where(paper_accounts.c.account_id == account_id)
            )).mappings().all()
            if not account_order_rows:
                raise LookupError("Paper account is not initialized.")
            account = account_order_rows[0]
            order_rows = [
                row for row in account_order_rows
                if row["side"] is not None
            ]
            fill_rows = (await connection.execute(
                select(
                    paper_fills.c.side,
                    func.count().label("fill_count"),
                    func.sum(paper_fills.c.notional_jpy).label("notional_total"),
                    func.sum(paper_fills.c.fee_jpy).label("fee_total"),
                )
                .where(paper_fills.c.account_id == account_id)
                .group_by(paper_fills.c.side)
            )).all()
            exit_rows = (await connection.execute(
                select(
                    paper_realized_exits.c.exit_id,
                    paper_realized_exits.c.sell_order_id,
                    paper_realized_exits.c.realized_pnl_jpy,
                    paper_realized_exits.c.entry_order_id,
                    paper_orders.c.metadata_json,
                )
                .select_from(paper_realized_exits.outerjoin(
                    paper_orders,
                    paper_realized_exits.c.entry_order_id == paper_orders.c.order_id,
                ))
                .where(paper_realized_exits.c.account_id == account_id)
                .order_by(paper_realized_exits.c.timestamp_ms.asc())
            )).all()
            open_lot_rows = (await connection.execute(
                select(
                    paper_position_lots.c.pair,
                    paper_position_lots.c.quantity_remaining,
                    paper_position_lots.c.cost_basis_remaining_jpy,
                    paper_position_lots.c.entry_order_id,
                    paper_orders.c.metadata_json,
                )
                .select_from(paper_position_lots.outerjoin(
                    paper_orders,
                    paper_position_lots.c.entry_order_id == paper_orders.c.order_id,
                ))
                .where(
                    paper_position_lots.c.account_id == account_id,
                    paper_position_lots.c.quantity_remaining > 0,
                )
                .order_by(
                    paper_position_lots.c.pair.asc(),
                    paper_position_lots.c.opened_at_ms.asc(),
                    paper_position_lots.c.lot_id.asc(),
                )
            )).all()

        order_counts = {str(row.side): int(row.order_count) for row in order_rows}
        buy_turnover = Decimal("0")
        sell_turnover = Decimal("0")
        total_fees = Decimal("0")
        total_fills = 0
        for row in fill_rows:
            notional = Decimal(row.notional_total or 0)
            total_fees += Decimal(row.fee_total or 0)
            total_fills += int(row.fill_count)
            if row.side == "buy":
                buy_turnover += notional
            elif row.side == "sell":
                sell_turnover += notional

        # A SELL that spans several FIFO lots creates several allocation rows. Re-aggregate
        # by sell order so account-level exit counts remain counts of actual SELL fills.
        account_exit_pnl_by_fill: dict[str, Decimal] = {}
        strategy_exit_pnl_by_fill: dict[str, dict[str, Decimal]] = {}
        unattributed_exit_fills: set[str] = set()
        unattributed_exit_pnl_by_fill: dict[str, Decimal] = {}
        for row in exit_rows:
            realized_value = Decimal(row.realized_pnl_jpy)
            fill_key = (
                str(row.sell_order_id)
                if row.sell_order_id
                else f"legacy:{row.exit_id}"
            )
            account_exit_pnl_by_fill[fill_key] = (
                account_exit_pnl_by_fill.get(fill_key, Decimal("0")) + realized_value
            )
            metadata = row.metadata_json if isinstance(row.metadata_json, dict) else {}
            strategy = metadata.get("strategy")
            # Old single-row exits have no sell_order_id. They predate reliable lot-level
            # attribution, so keep them unattributed even if they carry an old entry reference.
            if (
                not row.sell_order_id
                or not row.entry_order_id
                or not isinstance(strategy, str)
                or not strategy
            ):
                unattributed_exit_fills.add(fill_key)
                unattributed_exit_pnl_by_fill[fill_key] = (
                    unattributed_exit_pnl_by_fill.get(fill_key, Decimal("0")) + realized_value
                )
                continue
            fills = strategy_exit_pnl_by_fill.setdefault(strategy, {})
            fills[fill_key] = fills.get(fill_key, Decimal("0")) + realized_value

        exits = list(account_exit_pnl_by_fill.values())
        strategy_realized_outcomes = []
        for strategy, fill_values in sorted(strategy_exit_pnl_by_fill.items()):
            values = list(fill_values.values())
            wins = [value for value in values if value > 0]
            losses = [value for value in values if value < 0]
            gross_profit_for_strategy = sum(wins, Decimal("0"))
            gross_loss_for_strategy = abs(sum(losses, Decimal("0")))
            strategy_realized_outcomes.append({
                "strategy": strategy,
                "realized_exit_count": len(values),
                "winning_exits": len(wins),
                "losing_exits": len(losses),
                "breakeven_exits": len(values) - len(wins) - len(losses),
                "win_rate_pct": (
                    Decimal(len(wins)) * Decimal("100") / Decimal(len(values))
                    if values else Decimal("0")
                ),
                "net_realized_pnl_jpy": sum(values, Decimal("0")),
                "gross_profit_jpy": gross_profit_for_strategy,
                "gross_loss_jpy": gross_loss_for_strategy,
                "profit_factor": (
                    gross_profit_for_strategy / gross_loss_for_strategy
                    if gross_loss_for_strategy > 0 else None
                ),
            })
        winners = [value for value in exits if value > 0]
        losers = [value for value in exits if value < 0]
        gross_profit = sum(winners, Decimal("0"))
        gross_loss = abs(sum(losers, Decimal("0")))

        # Open inventory is attributed to the strategy stored on each originating BUY.
        # Legacy lots with missing entry metadata remain explicitly unattributed.
        strategy_open_positions: dict[str, dict[str, dict]] = {}
        unattributed_open_positions: dict[str, dict] = {}
        for row in open_lot_rows:
            pair = str(row.pair)
            quantity = Decimal(row.quantity_remaining)
            cost_basis = Decimal(row.cost_basis_remaining_jpy)
            metadata = row.metadata_json if isinstance(row.metadata_json, dict) else {}
            strategy = metadata.get("strategy")
            if not isinstance(strategy, str) or not strategy.strip():
                target = unattributed_open_positions
            else:
                target = strategy_open_positions.setdefault(strategy.strip(), {})
            position = target.setdefault(pair, {
                "pair": pair,
                "open_lot_count": 0,
                "quantity": Decimal("0"),
                "cost_basis_jpy": Decimal("0"),
            })
            position["open_lot_count"] += 1
            position["quantity"] += quantity
            position["cost_basis_jpy"] += cost_basis

        strategy_open_exposure = [
            {
                "strategy": strategy,
                "positions": [positions[pair] for pair in sorted(positions)],
            }
            for strategy, positions in sorted(strategy_open_positions.items())
        ]
        unattributed_open_exposure = [
            unattributed_open_positions[pair]
            for pair in sorted(unattributed_open_positions)
        ]
        return {
            "initial_cash_jpy": Decimal(account["initial_cash_jpy"]),
            "cash_balance_jpy": Decimal(account["cash_balance_jpy"]),
            "total_orders": sum(order_counts.values()),
            "buy_orders": order_counts.get("buy", 0),
            "sell_orders": order_counts.get("sell", 0),
            "total_fills": total_fills,
            "total_fees_jpy": total_fees,
            "buy_turnover_jpy": buy_turnover,
            "sell_turnover_jpy": sell_turnover,
            "realized_exit_count": len(exits),
            "winning_exits": len(winners),
            "losing_exits": len(losers),
            "breakeven_exits": len(exits) - len(winners) - len(losers),
            "gross_profit_jpy": gross_profit,
            "gross_loss_jpy": gross_loss,
            "net_realized_pnl_jpy": sum(exits, Decimal("0")),
            "profit_factor": gross_profit / gross_loss if gross_loss > 0 else None,
            "win_rate_pct": (
                Decimal(len(winners)) * Decimal("100") / Decimal(len(exits))
                if exits else Decimal("0")
            ),
            "average_winning_exit_jpy": (
                gross_profit / Decimal(len(winners)) if winners else Decimal("0")
            ),
            "average_losing_exit_jpy": (
                sum(losers, Decimal("0")) / Decimal(len(losers)) if losers else Decimal("0")
            ),
            "strategy_realized_outcomes": strategy_realized_outcomes,
            "unattributed_exit_count": len(unattributed_exit_fills),
            "unattributed_realized_pnl_jpy": sum(
                unattributed_exit_pnl_by_fill.values(), Decimal("0")
            ),
            "strategy_open_exposure": strategy_open_exposure,
            "unattributed_open_exposure": unattributed_open_exposure,
        }

    async def get_portfolio_snapshot(
        self,
        *,
        limit: int = 25,
        account_id: str = DEFAULT_PAPER_ACCOUNT_ID,
    ) -> PaperPortfolioResponse:
        if not 1 <= limit <= 100:
            raise ValueError("Paper history limit must be between 1 and 100.")
        async with self.engine.connect() as connection:
            account = (await connection.execute(
                select(paper_accounts).where(paper_accounts.c.account_id == account_id)
            )).mappings().first()
            if account is None:
                raise LookupError("Paper account is not initialized.")
            control_columns = {
                "stop_price_jpy": paper_position_controls.c.stop_price_jpy,
                "target_price_jpy": paper_position_controls.c.target_price_jpy,
                "trailing_stop_bps": paper_position_controls.c.trailing_stop_bps,
                "high_watermark_price_jpy": paper_position_controls.c.high_watermark_price_jpy,
                "target_triggered": paper_position_controls.c.target_triggered,
                "controls_active": paper_position_controls.c.active,
                "unit_amount": paper_position_controls.c.unit_amount,
                "minimum_amount": paper_position_controls.c.minimum_amount,
            }
            position_rows = (await connection.execute(
                select(
                    paper_positions,
                    paper_position_controls.c.pair.label("_control_pair"),
                    *(
                        column.label(f"_control_{name}")
                        for name, column in control_columns.items()
                    ),
                )
                .select_from(paper_positions.outerjoin(
                    paper_position_controls,
                    (paper_positions.c.account_id == paper_position_controls.c.account_id)
                    & (paper_positions.c.pair == paper_position_controls.c.pair),
                ))
                .where(
                    paper_positions.c.account_id == account_id,
                    paper_positions.c.quantity > 0,
                )
                .order_by(paper_positions.c.pair.asc())
            )).mappings().all()
            positions = []
            control_names = set(control_columns)
            for row in position_rows:
                values = dict(row)
                has_control = values.pop("_control_pair") is not None
                for name in control_names:
                    control_value = values.pop(f"_control_{name}")
                    if has_control:
                        values[name] = control_value
                positions.append(values)
            orders = (await connection.execute(
                select(paper_orders).where(
                    paper_orders.c.account_id == account_id
                ).order_by(paper_orders.c.created_at_ms.desc()).limit(limit)
            )).mappings().all()
            fills = (await connection.execute(
                select(paper_fills).where(
                    paper_fills.c.account_id == account_id
                ).order_by(paper_fills.c.timestamp_ms.desc()).limit(limit)
            )).mappings().all()
            entries = (await connection.execute(
                select(paper_ledger_entries).where(
                    paper_ledger_entries.c.account_id == account_id
                ).order_by(paper_ledger_entries.c.timestamp_ms.desc()).limit(limit)
            )).mappings().all()

        ledger_rows = []
        for row in entries:
            values = dict(row)
            values["metadata"] = values.pop("metadata_json", {}) or {}
            ledger_rows.append(PaperLedgerEntryResponse.model_validate(values))
        open_position_models = [
            PaperPositionResponse.model_validate(dict(row))
            for row in positions
        ]
        return PaperPortfolioResponse(
            account=PaperAccountResponse.model_validate(dict(account)),
            open_positions=open_position_models,
            recent_orders=[self._order_model(dict(row)) for row in orders],
            recent_fills=[PaperFillResponse.model_validate(dict(row)) for row in fills],
            recent_ledger_entries=ledger_rows,
        )

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()
