"""Async SQL storage for normalized market events (SQLite or PostgreSQL)."""

from typing import Any

from sqlalchemy import BigInteger, Column, Index, JSON, MetaData, String, Table, func, or_, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from sanny_crypto.database import create_database_engine, initialize_metadata

from sanny_crypto.market_data.models import NormalizedMarketEvent


metadata = MetaData()
market_events = Table(
    "market_events",
    metadata,
    Column("event_id", String(64), primary_key=True),
    Column("exchange", String(32), nullable=False),
    Column("pair", String(40), nullable=False),
    Column("event_type", String(24), nullable=False),
    Column("source", String(32), nullable=False),
    Column("event_timestamp_ms", BigInteger, nullable=False),
    Column("received_at_ms", BigInteger, nullable=False),
    Column("sequence_id", String(64), nullable=True),
    Column("payload", JSON, nullable=False),
)
Index("ix_market_events_pair_type_received", market_events.c.pair, market_events.c.event_type, market_events.c.received_at_ms)
Index(
    "ix_market_events_pair_type_timestamp_received",
    market_events.c.pair, market_events.c.event_type,
    market_events.c.event_timestamp_ms, market_events.c.received_at_ms,
)
Index("ix_market_events_exchange_timestamp", market_events.c.exchange, market_events.c.event_timestamp_ms)

backfill_checkpoints = Table(
    "market_data_backfill_checkpoints",
    metadata,
    Column("pair", String(40), primary_key=True),
    Column("interval", String(8), primary_key=True),
    Column("utc_date", String(8), primary_key=True),
    Column("completed", BigInteger, nullable=False, default=0),
    Column("attempts", BigInteger, nullable=False, default=0),
    Column("last_error", String(240), nullable=True),
    Column("updated_at_ms", BigInteger, nullable=False),
)


class SQLAlchemyMarketEventRepository:
    """Append-only event repository with event-ID conflict protection."""

    def __init__(self, database_url: str, *, engine: AsyncEngine | None = None) -> None:
        self.engine = engine or create_database_engine(database_url)
        self._owns_engine = engine is None

    async def initialize(self) -> None:
        async with self.engine.begin() as connection:
            await initialize_metadata(connection, metadata)

    async def list_completed_backfill_jobs(
        self, *, pairs: list[str], start_date: str, end_date: str
    ) -> set[tuple[str, str, str]]:
        """Return completed pair/timeframe/UTC-date keys for a bounded date window."""
        normalized_pairs = sorted({pair.strip().lower() for pair in pairs if pair.strip()})
        if not normalized_pairs:
            return set()
        if len(start_date) != 8 or len(end_date) != 8 or end_date < start_date:
            raise ValueError("Backfill date range must use ordered YYYYMMDD dates.")
        statement = select(
            backfill_checkpoints.c.pair,
            backfill_checkpoints.c.interval,
            backfill_checkpoints.c.utc_date,
        ).where(
            backfill_checkpoints.c.pair.in_(normalized_pairs),
            backfill_checkpoints.c.utc_date >= start_date,
            backfill_checkpoints.c.utc_date <= end_date,
            backfill_checkpoints.c.completed == 1,
        )
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).all()
        return {(str(row.pair), str(row.interval), str(row.utc_date)) for row in rows}

    async def mark_backfill_completed(
        self, *, pair: str, interval: str, utc_date: str, now_ms: int
    ) -> None:
        """Persist success only after all candles for the date were ingested."""
        self._validate_backfill_key(pair, interval, utc_date)
        values = {
            "pair": pair.strip().lower(), "interval": interval, "utc_date": utc_date,
            "completed": 1, "attempts": 1, "last_error": None, "updated_at_ms": now_ms,
        }
        await self._upsert_backfill_checkpoint(values, increment_attempts=False)

    async def mark_backfill_failed(
        self, *, pair: str, interval: str, utc_date: str, error: str, now_ms: int
    ) -> None:
        """Persist a retryable failure; failures never count as completed."""
        self._validate_backfill_key(pair, interval, utc_date)
        values = {
            "pair": pair.strip().lower(), "interval": interval, "utc_date": utc_date,
            "completed": 0, "attempts": 1, "last_error": " ".join(error.split())[:240],
            "updated_at_ms": now_ms,
        }
        await self._upsert_backfill_checkpoint(values, increment_attempts=True)

    @staticmethod
    def _validate_backfill_key(pair: str, interval: str, utc_date: str) -> None:
        from datetime import datetime
        if not pair.strip() or interval not in {"1min", "5min", "15min"}:
            raise ValueError("Invalid backfill pair or interval.")
        if len(utc_date) != 8:
            raise ValueError("Backfill date must use YYYYMMDD.")
        datetime.strptime(utc_date, "%Y%m%d")

    async def _upsert_backfill_checkpoint(
        self, values: dict[str, Any], *, increment_attempts: bool
    ) -> None:
        dialect = self.engine.dialect.name
        if dialect == "sqlite":
            insert = sqlite_insert(backfill_checkpoints).values(**values)
        elif dialect == "postgresql":
            insert = postgresql_insert(backfill_checkpoints).values(**values)
        else:
            raise RuntimeError("Backfill checkpoints require SQLite or PostgreSQL.")
        updates = {
            "completed": insert.excluded.completed,
            "last_error": insert.excluded.last_error,
            "updated_at_ms": insert.excluded.updated_at_ms,
        }
        if increment_attempts:
            updates["attempts"] = backfill_checkpoints.c.attempts + 1
        else:
            updates["attempts"] = backfill_checkpoints.c.attempts + 1
        statement = insert.on_conflict_do_update(
            index_elements=["pair", "interval", "utc_date"], set_=updates
        )
        async with self.engine.begin() as connection:
            await connection.execute(statement)

    async def append_event(self, event: NormalizedMarketEvent) -> bool:
        values: dict[str, Any] = event.model_dump()
        dialect = self.engine.dialect.name
        if dialect == "sqlite":
            statement = sqlite_insert(market_events).values(**values).on_conflict_do_nothing(
                index_elements=["event_id"]
            )
        elif dialect == "postgresql":
            statement = postgresql_insert(market_events).values(**values).on_conflict_do_nothing(
                index_elements=["event_id"]
            )
        else:
            statement = market_events.insert().values(**values)

        async with self.engine.begin() as connection:
            result = await connection.execute(statement)
        return result.rowcount == 1

    async def append_events(self, events: list[NormalizedMarketEvent]) -> int:
        """Insert a batch of normalized events in one transaction; return inserted rows."""
        if not events:
            return 0
        values = [event.model_dump() for event in events]
        dialect = self.engine.dialect.name
        if dialect == "sqlite":
            statement = sqlite_insert(market_events).on_conflict_do_nothing(
                index_elements=["event_id"]
            )
        elif dialect == "postgresql":
            statement = postgresql_insert(market_events).on_conflict_do_nothing(
                index_elements=["event_id"]
            )
        else:
            statement = market_events.insert()

        async with self.engine.begin() as connection:
            result = await connection.execute(statement, values)
        return max(0, int(result.rowcount or 0))

    async def count_candle_events_by_utc_day(
        self,
        *,
        pairs: list[str],
        start_timestamp_ms: int,
        end_timestamp_ms: int,
    ) -> dict[tuple[str, str, int], int]:
        """Count persisted candle timestamps per pair/timeframe/UTC day in one query."""
        normalized_pairs = sorted({pair.strip().lower() for pair in pairs if pair.strip()})
        if not normalized_pairs:
            return {}
        if start_timestamp_ms < 0 or end_timestamp_ms <= start_timestamp_ms:
            raise ValueError("Candle timestamp range is invalid.")
        utc_day_bucket = func.floor(
            market_events.c.event_timestamp_ms / 86_400_000
        ).label("utc_day_bucket")
        interval_value = market_events.c.payload["interval"].as_string()
        statement = (
            select(
                market_events.c.pair,
                interval_value.label("interval"),
                utc_day_bucket,
                func.count(
                    func.distinct(market_events.c.event_timestamp_ms)
                ).label("candle_count"),
            )
            .where(
                market_events.c.pair.in_(normalized_pairs),
                market_events.c.event_type == "candle",
                interval_value.in_(("1min", "5min", "15min")),
                market_events.c.event_timestamp_ms >= start_timestamp_ms,
                market_events.c.event_timestamp_ms < end_timestamp_ms,
            )
            .group_by(
                market_events.c.pair,
                interval_value,
                utc_day_bucket,
            )
        )
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).all()
        return {
            (str(row.pair), str(row.interval), int(row.utc_day_bucket)): int(row.candle_count)
            for row in rows
        }

    async def count_candle_events_for_range(
        self,
        *,
        pair: str,
        interval: str,
        start_timestamp_ms: int,
        end_timestamp_ms: int,
    ) -> int:
        """Count persisted unique candle timestamps for one pair/timeframe/range."""
        if interval not in {"1min", "5min", "15min"}:
            raise ValueError("Unsupported candle interval.")
        if start_timestamp_ms < 0 or end_timestamp_ms <= start_timestamp_ms:
            raise ValueError("Candle timestamp range is invalid.")
        statement = select(
            func.count(func.distinct(market_events.c.event_timestamp_ms))
        ).where(
            market_events.c.pair == pair.strip().lower(),
            market_events.c.event_type == "candle",
            market_events.c.payload["interval"].as_string() == interval,
            market_events.c.event_timestamp_ms >= start_timestamp_ms,
            market_events.c.event_timestamp_ms < end_timestamp_ms,
        )
        async with self.engine.connect() as connection:
            result = await connection.scalar(statement)
        return int(result or 0)

    async def list_events(
        self,
        *,
        limit: int = 100,
        pair: str | None = None,
        event_type: str | None = None,
    ) -> list[NormalizedMarketEvent]:
        if not 1 <= limit <= 1000:
            raise ValueError("Event query limit must be between 1 and 1000.")
        statement = select(market_events).order_by(market_events.c.received_at_ms.desc())
        if pair:
            statement = statement.where(market_events.c.pair == pair.strip().lower())
        if event_type:
            statement = statement.where(market_events.c.event_type == event_type)
        statement = statement.limit(limit)

        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [NormalizedMarketEvent.model_validate(dict(row)) for row in rows]

    async def list_candle_events(
        self,
        *,
        pair: str,
        interval: str | None = None,
        limit: int = 12_000,
    ) -> list[NormalizedMarketEvent]:
        """Return bounded candle history for one pair and optional timeframe."""
        if not 1 <= limit <= 36_000:
            raise ValueError("Candle event query limit must be between 1 and 36000.")
        if interval is not None and interval not in {"1min", "5min", "15min"}:
            raise ValueError("Unsupported candle interval.")
        filters = [
            market_events.c.pair == pair.strip().lower(),
            market_events.c.event_type == "candle",
        ]
        if interval is not None:
            filters.append(market_events.c.payload["interval"].as_string() == interval)
        # Old stream deployments may have stored many evolving open-candle snapshots.
        # Exclude those from historical queries before applying LIMIT, or they can crowd
        # valid closed bars out of a bounded result set.
        filters.append(or_(
            market_events.c.source == "rest_historical",
            market_events.c.payload["is_closed"].as_boolean().is_(True),
        ))
        ranked_revisions = (
            select(
                market_events.c.event_id,
                func.row_number().over(
                    partition_by=(
                        market_events.c.event_timestamp_ms,
                        market_events.c.payload["interval"].as_string(),
                    ),
                    order_by=(
                        market_events.c.received_at_ms.desc(),
                        market_events.c.event_id.desc(),
                    ),
                ).label("revision_rank"),
            )
            .where(*filters)
            .subquery()
        )
        statement = (
            select(market_events)
            .join(
                ranked_revisions,
                market_events.c.event_id == ranked_revisions.c.event_id,
            )
            .where(ranked_revisions.c.revision_rank == 1)
            .order_by(market_events.c.event_timestamp_ms.desc())
            .limit(limit)
        )
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [NormalizedMarketEvent.model_validate(dict(row)) for row in rows]

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()
