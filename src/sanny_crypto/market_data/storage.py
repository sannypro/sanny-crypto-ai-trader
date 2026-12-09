"""Async SQL storage for normalized market events (SQLite or PostgreSQL)."""

import logging
import time
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from collections import Counter
from typing import Any

from sqlalchemy import BigInteger, Column, Index, JSON, MetaData, String, Table, cast, event as sqlalchemy_event, func, or_, select, text, tuple_
from sqlalchemy.dialects.postgresql import distinct_on, insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from sanny_crypto.database import create_database_engine, initialize_metadata

from sanny_crypto.market_data.models import NormalizedMarketEvent


CANDLE_COVERAGE_QUERY_TIMEOUT_MS = 15_000
LOGGER = logging.getLogger("uvicorn.error")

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


def _build_postgresql_candle_history_statement(*, pair: str, interval: str, limit: int, start_timestamp_ms: int | None = None, end_timestamp_ms: int | None = None):
    """Select complete latest-revision candle rows in one ordered index scan.

    Selecting the payload directly avoids a second primary-key lookup for every
    candle selected by DISTINCT ON. The partial index already supports the pair,
    interval, closed-candle filter, and newest-first revision ordering.
    """
    return (
        select(market_events)
        .where(
            market_events.c.pair == pair.strip().lower(),
            market_events.c.event_type == "candle",
            market_events.c.payload["interval"].as_string() == interval,
            *([market_events.c.event_timestamp_ms >= start_timestamp_ms] if start_timestamp_ms is not None else []),
            *([market_events.c.event_timestamp_ms < end_timestamp_ms] if end_timestamp_ms is not None else []),
            or_(
                market_events.c.source == "rest_historical",
                market_events.c.payload["is_closed"].as_boolean().is_(True),
            ),
        )
        .ext(distinct_on(market_events.c.event_timestamp_ms))
        .order_by(
            market_events.c.event_timestamp_ms.desc(),
            market_events.c.received_at_ms.desc(),
            market_events.c.event_id.desc(),
        )
        .limit(limit)
    )


class SQLAlchemyMarketEventRepository:
    """Append-only event repository with event-ID conflict protection."""

    def __init__(self, database_url: str, *, engine: AsyncEngine | None = None) -> None:
        self.engine = engine or create_database_engine(database_url)
        self._owns_engine = engine is None
        self._write_timing_window: Counter[str] = Counter()
        self._read_timing_window: Counter[str] = Counter()
        self._pool_lifecycle_window: Counter[str] = Counter()
        self._pool_event_target = getattr(self.engine, "sync_engine", None)
        self._pool_event_listeners = {
            "connect": self._on_pool_connect,
            "checkout": self._on_pool_checkout,
            "checkin": self._on_pool_checkin,
            "invalidate": self._on_pool_invalidate,
            "soft_invalidate": self._on_pool_soft_invalidate,
            "close": self._on_pool_close,
            "reset": self._on_pool_reset,
        }
        if self._pool_event_target is not None:
            for event_name, listener in self._pool_event_listeners.items():
                sqlalchemy_event.listen(self._pool_event_target, event_name, listener)

    def _record_pool_event(self, phase: str) -> None:
        self._pool_lifecycle_window[f"pool_{phase}_count"] += 1

    def _on_pool_connect(self, dbapi_connection, connection_record) -> None:
        connection_record.info["sanny_pool_created_at"] = time.perf_counter()
        self._record_pool_event("connect")

    def _on_pool_checkout(
        self, dbapi_connection, connection_record, connection_proxy
    ) -> None:
        self._record_pool_event("checkout")
        created_at = connection_record.info.get("sanny_pool_created_at")
        if created_at is not None:
            age_ms = round((time.perf_counter() - created_at) * 1000)
            self._pool_lifecycle_window["pool_connection_age_count"] += 1
            self._pool_lifecycle_window["pool_connection_age_total_ms"] += age_ms
            self._pool_lifecycle_window["pool_connection_age_max_ms"] = max(
                self._pool_lifecycle_window["pool_connection_age_max_ms"], age_ms
            )

    def _on_pool_checkin(self, dbapi_connection, connection_record) -> None:
        self._record_pool_event("checkin")

    def _on_pool_invalidate(
        self, dbapi_connection, connection_record, exception
    ) -> None:
        self._record_pool_event("invalidate")

    def _on_pool_soft_invalidate(
        self, dbapi_connection, connection_record, exception
    ) -> None:
        self._record_pool_event("soft_invalidate")

    def _on_pool_close(self, dbapi_connection, connection_record) -> None:
        self._record_pool_event("close")

    def _on_pool_reset(
        self, dbapi_connection, connection_record, reset_state
    ) -> None:
        self._record_pool_event("reset")

    def drain_pool_lifecycle_window(self) -> dict[str, int]:
        snapshot = dict(self._pool_lifecycle_window)
        self._pool_lifecycle_window.clear()
        return snapshot

    def _record_read_timing(
        self,
        method: str,
        started_at: float,
        *,
        rows: int = 0,
        error: Exception | None = None,
    ) -> None:
        prefix = f"repository_read_{method}"
        duration_ms = round((time.perf_counter() - started_at) * 1000)
        self._read_timing_window[f"{prefix}_count"] += 1
        self._read_timing_window[f"{prefix}_total_ms"] += duration_ms
        self._read_timing_window[f"{prefix}_max_ms"] = max(
            self._read_timing_window[f"{prefix}_max_ms"], duration_ms
        )
        self._read_timing_window[f"{prefix}_rows_total"] += rows
        if error is not None:
            self._read_timing_window[f"{prefix}_errors"] += 1
            original = getattr(error, "orig", None)
            sqlstate = (
                getattr(error, "sqlstate", None)
                or getattr(original, "sqlstate", None)
            )
            if (
                isinstance(error, TimeoutError)
                or "timeout" in type(error).__name__.lower()
                or sqlstate == "57014"
            ):
                self._read_timing_window[f"{prefix}_timeouts"] += 1

    def _record_read_phase(self, method: str, phase: str, started_at: float) -> None:
        prefix = f"repository_read_{method}_{phase}"
        duration_ms = round((time.perf_counter() - started_at) * 1000)
        self._read_timing_window[f"{prefix}_count"] += 1
        self._read_timing_window[f"{prefix}_total_ms"] += duration_ms
        self._read_timing_window[f"{prefix}_max_ms"] = max(
            self._read_timing_window[f"{prefix}_max_ms"], duration_ms
        )

    @asynccontextmanager
    async def _timed_read_connection(self, method: str, *, transactional: bool = False):
        """Measure pool checkout/release around a bounded read operation."""
        connection_context = (
            self.engine.begin() if transactional else self.engine.connect()
        )
        acquire_started = time.perf_counter()
        try:
            connection = await connection_context.__aenter__()
        except Exception:
            self._record_read_phase(method, "connection_acquire", acquire_started)
            raise
        self._record_read_phase(method, "connection_acquire", acquire_started)
        try:
            yield connection
        except BaseException as exc:
            release_started = time.perf_counter()
            try:
                await connection_context.__aexit__(
                    type(exc), exc, exc.__traceback__
                )
            finally:
                self._record_read_phase(method, "connection_release", release_started)
            raise
        else:
            release_started = time.perf_counter()
            try:
                await connection_context.__aexit__(None, None, None)
            finally:
                self._record_read_phase(method, "connection_release", release_started)

    async def _execute_read_statement(
        self,
        method: str,
        connection,
        statement,
        parameters=None,
        *,
        phase: str = "statement_execute",
    ):
        started = time.perf_counter()
        try:
            if parameters is None:
                result = await connection.execute(statement)
            else:
                result = await connection.execute(statement, parameters)
        except Exception:
            self._record_read_phase(method, phase, started)
            raise
        self._record_read_phase(method, phase, started)
        return result

    def _materialize_read_result(
        self,
        method: str,
        result,
        *,
        mappings: bool = True,
        scalar: bool = False,
    ):
        started = time.perf_counter()
        try:
            if scalar:
                value = result.scalar()
            elif mappings:
                value = result.mappings().all()
            else:
                value = result.all()
        except Exception:
            self._record_read_phase(method, "result_materialize", started)
            raise
        self._record_read_phase(method, "result_materialize", started)
        return value

    async def _execute_read_rows(
        self,
        method: str,
        connection,
        statement,
        parameters=None,
        *,
        mappings: bool = True,
    ):
        result = await self._execute_read_statement(
            method, connection, statement, parameters
        )
        return self._materialize_read_result(
            method, result, mappings=mappings
        )

    async def _execute_read_scalar(
        self, method: str, connection, statement
    ):
        result = await self._execute_read_statement(
            method, connection, statement
        )
        return self._materialize_read_result(
            method, result, scalar=True
        )

    async def _set_read_statement_timeout(
        self, method: str, connection, timeout_ms: int
    ) -> None:
        await self._execute_read_statement(
            method,
            connection,
            text("SELECT set_config('statement_timeout', :timeout, true)"),
            {"timeout": f"{timeout_ms}ms"},
            phase="statement_timeout_setup",
        )

    def drain_read_timing_window(self) -> dict[str, int]:
        snapshot = dict(self._read_timing_window)
        self._read_timing_window.clear()
        return snapshot

    def _record_write_timing(self, phase: str, duration_ms: int) -> None:
        self._write_timing_window[f"{phase}_count"] += 1
        self._write_timing_window[f"{phase}_total_ms"] += duration_ms
        self._write_timing_window[f"{phase}_max_ms"] = max(
            self._write_timing_window[f"{phase}_max_ms"], duration_ms
        )

    def drain_write_timing_window(self) -> dict[str, int]:
        snapshot = dict(self._write_timing_window)
        self._write_timing_window.clear()
        return snapshot

    async def initialize(self) -> None:
        async with self.engine.begin() as connection:
            await initialize_metadata(connection, metadata)

    @asynccontextmanager
    async def _write_transaction(self):
        """Time connection checkout, transaction begin/finish, and connection release separately."""
        connection_context = self.engine.connect()
        acquire_started = time.perf_counter()
        connection = await connection_context.__aenter__()
        self._record_write_timing(
            "repository_connection_acquire",
            round((time.perf_counter() - acquire_started) * 1000),
        )
        try:
            begin_started = time.perf_counter()
            transaction = connection.begin()
            await transaction.__aenter__()
            self._record_write_timing(
                "repository_transaction_begin",
                round((time.perf_counter() - begin_started) * 1000),
            )
            try:
                yield connection
            except BaseException as exc:
                completion_started = time.perf_counter()
                try:
                    await transaction.__aexit__(
                        type(exc), exc, exc.__traceback__
                    )
                finally:
                    self._record_write_timing(
                        "repository_transaction_complete",
                        round((time.perf_counter() - completion_started) * 1000),
                    )
                raise
            else:
                completion_started = time.perf_counter()
                try:
                    await transaction.__aexit__(None, None, None)
                finally:
                    self._record_write_timing(
                        "repository_transaction_complete",
                        round((time.perf_counter() - completion_started) * 1000),
                    )
        finally:
            release_started = time.perf_counter()
            try:
                await connection_context.__aexit__(None, None, None)
            finally:
                self._record_write_timing(
                    "repository_connection_release",
                    round((time.perf_counter() - release_started) * 1000),
                )

    async def append_event(self, event: NormalizedMarketEvent) -> bool:
        started = time.perf_counter()
        values: dict[str, Any] = event.model_dump()
        self._record_write_timing(
            "repository_serialize",
            round((time.perf_counter() - started) * 1000),
        )
        dialect = self.engine.dialect.name
        statement_started = time.perf_counter()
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
        self._record_write_timing(
            "repository_statement_prepare",
            round((time.perf_counter() - statement_started) * 1000),
        )

        async with self._write_transaction() as connection:
            execute_started = time.perf_counter()
            result = await connection.execute(statement)
            self._record_write_timing(
                "repository_sql_execute",
                round((time.perf_counter() - execute_started) * 1000),
            )
            materialize_started = time.perf_counter()
            inserted = result.rowcount == 1
            self._record_write_timing(
                "repository_result_materialize",
                round((time.perf_counter() - materialize_started) * 1000),
            )
        return inserted

    async def _append_events_returning_ids(
        self, events: list[NormalizedMarketEvent]
    ) -> set[str]:
        if not events:
            return set()
        serialization_started = time.perf_counter()
        unique_by_id: dict[str, NormalizedMarketEvent] = {}
        for event in events:
            unique_by_id.setdefault(event.event_id, event)
        unique_events = list(unique_by_id.values())
        self._record_write_timing(
            "repository_deduplication",
            round((time.perf_counter() - serialization_started) * 1000),
        )
        inserted_ids: set[str] = set()
        # 100 rows x 9 columns stays below SQLite's conservative bind limit.
        batch_size = 100
        dialect = self.engine.dialect.name
        async with self._write_transaction() as connection:
            for offset in range(0, len(unique_events), batch_size):
                serialization_started = time.perf_counter()
                batch_events = unique_events[offset : offset + batch_size]
                values = [event.model_dump() for event in batch_events]
                self._record_write_timing(
                    "repository_serialize",
                    round((time.perf_counter() - serialization_started) * 1000),
                )
                statement_started = time.perf_counter()
                if dialect == "sqlite":
                    statement = (
                        sqlite_insert(market_events)
                        .values(values)
                        .on_conflict_do_nothing(index_elements=["event_id"])
                        .returning(market_events.c.event_id)
                    )
                elif dialect == "postgresql":
                    statement = (
                        postgresql_insert(market_events)
                        .values(values)
                        .on_conflict_do_nothing(index_elements=["event_id"])
                        .returning(market_events.c.event_id)
                    )
                else:
                    statement = market_events.insert().values(values).returning(
                        market_events.c.event_id
                    )
                self._record_write_timing(
                    "repository_statement_prepare",
                    round((time.perf_counter() - statement_started) * 1000),
                )
                execute_started = time.perf_counter()
                result = await connection.execute(statement)
                self._record_write_timing(
                    "repository_sql_execute",
                    round((time.perf_counter() - execute_started) * 1000),
                )
                materialize_started = time.perf_counter()
                inserted_ids.update(
                    str(event_id) for event_id in result.scalars().all()
                )
                self._record_write_timing(
                    "repository_result_materialize",
                    round((time.perf_counter() - materialize_started) * 1000),
                )
        return inserted_ids

    async def append_events(self, events: list[NormalizedMarketEvent]) -> int:
        """Insert normalized events with bounded multi-row VALUES statements."""
        return len(await self._append_events_returning_ids(events))

    async def append_events_with_ids(
        self, events: list[NormalizedMarketEvent]
    ) -> set[str]:
        """Insert normalized events in bounded multi-row statements and return inserted IDs."""
        return await self._append_events_returning_ids(events)

    async def count_candle_events_by_utc_day(
        self,
        *,
        pairs: list[str],
        start_timestamp_ms: int,
        end_timestamp_ms: int,
        statement_timeout_ms: int = CANDLE_COVERAGE_QUERY_TIMEOUT_MS,
    ) -> dict[tuple[str, str, int], int]:
        """Count persisted candle timestamps per pair/timeframe/UTC day in one query."""
        normalized_pairs = sorted({pair.strip().lower() for pair in pairs if pair.strip()})
        if not normalized_pairs:
            return {}
        if start_timestamp_ms < 0 or end_timestamp_ms <= start_timestamp_ms:
            raise ValueError("Candle timestamp range is invalid.")
        if not 1 <= statement_timeout_ms <= 120_000:
            raise ValueError("Candle coverage statement timeout must be between 1 and 120000 ms.")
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
        method = "count_candle_events_by_utc_day"
        read_started = time.perf_counter()
        try:
            async with self._timed_read_connection(
                method, transactional=True
            ) as connection:
                if self.engine.dialect.name == "postgresql":
                    # The batched coverage scan spans several pairs and historical days.
                    # Bound it just like candle-history reads so it cannot monopolize the
                    # single Supavisor session indefinitely during refresh/scheduler overlap.
                    await self._set_read_statement_timeout(
                        method, connection, statement_timeout_ms
                    )
                rows = await self._execute_read_rows(
                    method, connection, statement, mappings=False
                )
        except Exception as exc:
            self._record_read_timing(method, read_started, error=exc)
            raise
        result = {
            (str(row.pair), str(row.interval), int(row.utc_day_bucket)): int(row.candle_count)
            for row in rows
        }
        self._record_read_timing(method, read_started, rows=len(rows))
        return result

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
        method = "count_candle_events_for_range"
        read_started = time.perf_counter()
        try:
            async with self._timed_read_connection(method) as connection:
                result = await self._execute_read_scalar(
                    method, connection, statement
                )
        except Exception as exc:
            self._record_read_timing(method, read_started, error=exc)
            raise
        self._record_read_timing(method, read_started, rows=1)
        return int(result or 0)

    async def get_candle_readiness_summary(
        self,
        *,
        pair: str,
        now_ms: int,
        required_counts: dict[str, int],
    ) -> dict[str, dict[str, int | None]] | None:
        """Summarize latest closed candles in PostgreSQL without exporting history rows."""
        if self.engine.dialect.name != "postgresql":
            return None
        normalized_pair = pair.strip().lower()
        expected_intervals = {"1min", "5min", "15min"}
        if set(required_counts) != expected_intervals or any(
            not 1 <= int(count) <= 12_000 for count in required_counts.values()
        ):
            raise ValueError("Candle readiness counts must cover all supported intervals.")
        statement = text("""
            WITH params AS (
                SELECT CAST(:now_ms AS bigint) AS now_ms
            ),
            interval_config(interval_name, interval_ms, required_count) AS (
                VALUES
                    ('1min', 60000::bigint, CAST(:one_required AS bigint)),
                    ('5min', 300000::bigint, CAST(:five_required AS bigint)),
                    ('15min', 900000::bigint, CAST(:fifteen_required AS bigint))
            ),
            selected AS (
                SELECT c.interval_name, c.interval_ms, c.required_count,
                       p.now_ms, m.pair, m.event_timestamp_ms,
                       m.received_at_ms, m.event_id, m.source, m.payload
                FROM interval_config c
                CROSS JOIN params p
                CROSS JOIN LATERAL (
                    SELECT DISTINCT ON (event_timestamp_ms)
                           pair, event_timestamp_ms, received_at_ms,
                           event_id, source, payload
                    FROM public.market_events
                    WHERE pair = :pair
                      AND event_type = 'candle'
                      AND payload->>'interval' = c.interval_name
                      AND event_timestamp_ms >=
                          p.now_ms - c.interval_ms * c.required_count * 2
                      -- Filter closed-candle eligibility before LIMIT. A current
                      -- rest_historical candle can be present before its interval closes;
                      -- if it consumes a slot here, the post-selection closed_valid filter
                      -- drops it without backfilling the slot from an older closed candle.
                      AND CASE
                          WHEN payload->>'is_closed' = 'false' THEN false
                          -- A true flag is not sufficient if the candle interval
                          -- has not ended relative to this readiness snapshot.
                          WHEN event_timestamp_ms > p.now_ms - c.interval_ms THEN false
                          WHEN payload->>'is_closed' = 'true' THEN true
                          WHEN source = 'rest_historical' THEN true
                          ELSE false
                      END
                    ORDER BY event_timestamp_ms DESC, received_at_ms DESC, event_id DESC
                    LIMIT c.required_count
                ) m
            ),
            parsed AS (
                -- event_timestamp_ms is the canonical indexed timestamp. Keep the
                -- payload timestamp integrity check as text equality, avoiding a
                -- per-row regex and bigint cast while preserving malformed-row rejection.
                -- Drop the wide JSON document after extracting required fields.
                SELECT interval_name, interval_ms, now_ms, pair,
                       event_timestamp_ms, received_at_ms, event_id, source,
                       payload->>'pair' AS payload_pair,
                       payload->>'interval' AS payload_interval,
                       payload->>'timestamp' AS payload_timestamp,
                       payload->>'is_closed' AS is_closed,
                       CASE
                           WHEN payload->>'open' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                           THEN (payload->>'open')::numeric
                       END AS open_value,
                       CASE
                           WHEN payload->>'high' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                           THEN (payload->>'high')::numeric
                       END AS high_value,
                       CASE
                           WHEN payload->>'low' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                           THEN (payload->>'low')::numeric
                       END AS low_value,
                       CASE
                           WHEN payload->>'close' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                           THEN (payload->>'close')::numeric
                       END AS close_value,
                       CASE
                           WHEN payload->>'volume' ~ '^[+-]?([0-9]+(\\.[0-9]*)?|\\.[0-9]+)([eE][+-]?[0-9]+)?$'
                           THEN (payload->>'volume')::numeric
                       END AS volume_value
                FROM selected
            ),
            classified AS (
                SELECT interval_name, interval_ms, received_at_ms, event_id,
                    event_timestamp_ms AS candle_ts,
                    COALESCE(
                        payload_timestamp = event_timestamp_ms::text
                        AND payload_pair = pair
                        AND payload_interval = interval_name
                        AND event_timestamp_ms >= 0
                        AND open_value > 0 AND high_value > 0
                        AND low_value > 0 AND close_value > 0
                        AND volume_value >= 0,
                        false
                    ) AS model_valid,
                    COALESCE(
                        CASE
                            WHEN is_closed = 'false' THEN false
                            WHEN event_timestamp_ms > now_ms - interval_ms THEN false
                            WHEN is_closed = 'true' THEN true
                            WHEN source = 'rest_historical' THEN true
                            ELSE false
                        END,
                        false
                    ) AS closed_valid,
                    COALESCE(
                        high_value >= GREATEST(open_value, close_value, low_value)
                        AND low_value <= LEAST(open_value, close_value, high_value),
                        false
                    ) AS ohlc_valid
                FROM parsed
            ),
            payload_deduped AS (
                SELECT DISTINCT ON (interval_name, candle_ts)
                       interval_name, interval_ms, candle_ts,
                       received_at_ms, event_id, ohlc_valid
                FROM classified
                WHERE model_valid AND closed_valid
                ORDER BY interval_name, candle_ts, received_at_ms DESC, event_id DESC
            ),
            ordered AS (
                SELECT interval_name, interval_ms, candle_ts, ohlc_valid,
                       lag(candle_ts) OVER (
                           PARTITION BY interval_name ORDER BY candle_ts
                       ) AS previous_ts
                FROM payload_deduped
            ),
            aggregate_stats AS (
                -- One pass computes candle counts, OHLC errors, and gap checks.
                SELECT interval_name,
                    count(*) AS candle_count,
                    min(candle_ts) AS first_ts,
                    max(candle_ts) AS last_ts,
                    count(*) FILTER (WHERE NOT ohlc_valid) AS invalid_ohlc_count,
                    count(*) FILTER (
                        WHERE previous_ts IS NOT NULL
                          AND candle_ts - previous_ts > interval_ms * 3
                    ) AS gap_count,
                    count(*) FILTER (
                        WHERE previous_ts IS NOT NULL
                          AND candle_ts <= previous_ts
                    ) AS non_monotonic_count
                FROM ordered
                GROUP BY interval_name
            )
            SELECT c.interval_name, c.interval_ms, c.required_count,
                   coalesce(a.candle_count, 0) AS candle_count,
                   a.first_ts, a.last_ts,
                   0::bigint AS invalid_or_unclosed_count,
                   coalesce(a.invalid_ohlc_count, 0) AS invalid_ohlc_count,
                   coalesce(a.gap_count, 0) AS gap_count,
                   coalesce(a.non_monotonic_count, 0) AS non_monotonic_count
            FROM interval_config c
            LEFT JOIN aggregate_stats a USING (interval_name)
            ORDER BY c.interval_ms
        """)
        method = "get_candle_readiness_summary"
        read_started = time.perf_counter()
        try:
            async with self._timed_read_connection(method) as connection:
                await self._set_read_statement_timeout(
                    method, connection, CANDLE_COVERAGE_QUERY_TIMEOUT_MS
                )
                rows = await self._execute_read_rows(
                    method,
                    connection,
                    statement,
                    {
                        "pair": normalized_pair,
                        "now_ms": int(now_ms),
                        "one_required": int(required_counts["1min"]),
                        "five_required": int(required_counts["5min"]),
                        "fifteen_required": int(required_counts["15min"]),
                    },
                )
        except Exception as exc:
            self._record_read_timing(method, read_started, error=exc)
            LOGGER.exception(
                "Candle readiness summary SQL failed: pair=%s duration_ms=%.1f",
                normalized_pair,
                (time.perf_counter() - read_started) * 1000,
            )
            raise
        result = {
            str(row["interval_name"]): {
                "candle_count": int(row["candle_count"] or 0),
                "first_ts": int(row["first_ts"]) if row["first_ts"] is not None else None,
                "last_ts": int(row["last_ts"]) if row["last_ts"] is not None else None,
                "invalid_or_unclosed_count": int(row["invalid_or_unclosed_count"] or 0),
                "invalid_ohlc_count": int(row["invalid_ohlc_count"] or 0),
                "gap_count": int(row["gap_count"] or 0),
                "non_monotonic_count": int(row["non_monotonic_count"] or 0),
            }
            for row in rows
        }
        self._record_read_timing(method, read_started, rows=len(rows))
        LOGGER.info(
            "Candle readiness summary SQL completed: pair=%s intervals=%d "
            "rows=%d duration_ms=%.1f",
            normalized_pair,
            len(required_counts),
            len(rows),
            (time.perf_counter() - read_started) * 1000,
        )
        return result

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

        method = "list_events"
        read_started = time.perf_counter()
        try:
            async with self._timed_read_connection(method) as connection:
                rows = await self._execute_read_rows(
                    method, connection, statement
                )
            events = [
                NormalizedMarketEvent.model_validate(dict(row)) for row in rows
            ]
        except Exception as exc:
            self._record_read_timing(method, read_started, error=exc)
            raise
        self._record_read_timing(method, read_started, rows=len(rows))
        return events

    async def list_candle_events(
        self,
        *,
        pair: str,
        interval: str | None = None,
        limit: int = 12_000,
        statement_timeout_ms: int | None = None,
        start_timestamp_ms: int | None = None,
        end_timestamp_ms: int | None = None,
    ) -> list[NormalizedMarketEvent]:
        """Return bounded candle history for one pair and optional timeframe."""
        if statement_timeout_ms is not None and not 1 <= statement_timeout_ms <= 120_000:
            raise ValueError("Candle history statement timeout must be between 1 and 120000 ms.")
        if start_timestamp_ms is not None and start_timestamp_ms < 0:
            raise ValueError("Candle history start timestamp cannot be negative.")
        if end_timestamp_ms is not None and end_timestamp_ms < 0:
            raise ValueError("Candle history end timestamp cannot be negative.")
        if (
            start_timestamp_ms is not None
            and end_timestamp_ms is not None
            and end_timestamp_ms <= start_timestamp_ms
        ):
            raise ValueError("Candle history end timestamp must be greater than its start timestamp.")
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
        if start_timestamp_ms is not None:
            filters.append(market_events.c.event_timestamp_ms >= start_timestamp_ms)
        if end_timestamp_ms is not None:
            filters.append(market_events.c.event_timestamp_ms < end_timestamp_ms)
        # Old stream deployments may have stored many evolving open-candle snapshots.
        # Exclude those from historical queries before applying LIMIT, or they can crowd
        # valid closed bars out of a bounded result set.
        filters.append(or_(
            market_events.c.source == "rest_historical",
            market_events.c.payload["is_closed"].as_boolean().is_(True),
        ))
        if self.engine.dialect.name == "postgresql" and interval is not None:
            # DISTINCT ON selects the newest revision for each timestamp before
            # LIMIT is applied. One ordered pass replaces the nested timestamp scan,
            # second DISTINCT ON, and event_id rejoin.
            statement = _build_postgresql_candle_history_statement(
                pair=pair,
                interval=interval,
                limit=limit,
                start_timestamp_ms=start_timestamp_ms,
                end_timestamp_ms=end_timestamp_ms,
            )
        else:
            # Keep the portable window-function path for SQLite and unfiltered
            # multi-timeframe history, where DISTINCT ON is not available.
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
        method = "list_candle_events"
        read_started = time.perf_counter()
        try:
            async with self._timed_read_connection(method) as connection:
                if statement_timeout_ms is not None and self.engine.dialect.name == "postgresql":
                    # Keep an unexpectedly slow readiness query from monopolizing the
                    # app's single Supavisor session. SET LOCAL is scoped to this
                    # transaction and is automatically reset when the connection closes.
                    await self._set_read_statement_timeout(
                        method, connection, statement_timeout_ms
                    )
                rows = await self._execute_read_rows(
                    method, connection, statement
                )
            events = [
                NormalizedMarketEvent.model_validate(dict(row)) for row in rows
            ]
        except Exception as exc:
            self._record_read_timing(method, read_started, error=exc)
            raise
        self._record_read_timing(method, read_started, rows=len(rows))
        return events

    async def list_candle_events_page(
        self,
        *,
        pair: str,
        interval: str,
        limit: int,
        statement_timeout_ms: int | None = None,
        start_timestamp_ms: int | None = None,
        end_timestamp_ms: int | None = None,
    ) -> list[NormalizedMarketEvent]:
        """Read one bounded, revision-deduplicated candle page.

        Pages are ordered newest-first. Pass the oldest timestamp from the previous
        page as end_timestamp_ms to continue strictly before that timestamp.
        """
        if interval not in {"1min", "5min", "15min"}:
            raise ValueError("Unsupported candle interval.")
        return await self.list_candle_events(
            pair=pair,
            interval=interval,
            limit=limit,
            statement_timeout_ms=statement_timeout_ms,
            start_timestamp_ms=start_timestamp_ms,
            end_timestamp_ms=end_timestamp_ms,
        )

    async def get_persisted_candle_timestamp_sets(
        self,
        *,
        checkpoints: list[dict],
    ) -> dict[tuple[str, str], set[int]]:
        """Read expected timestamp membership for at most three pairs in one bounded query."""
        if not checkpoints:
            return {}
        requested_by_pair_interval = {}
        for item in checkpoints:
            pair = str(item.get("pair", "")).strip().lower()
            interval = str(item.get("interval", ""))
            if not pair or interval not in {"1min", "5min", "15min"}:
                raise ValueError("Backfill checkpoint pair or interval is invalid.")
            timestamps = {int(value) for value in item.get("expected_timestamps_ms", [])}
            if not timestamps:
                raise ValueError("Backfill checkpoint timestamps cannot be empty.")
            requested_by_pair_interval.setdefault((pair, interval), set()).update(timestamps)
        pairs = sorted({pair for pair, _ in requested_by_pair_interval})
        intervals = sorted({interval for _, interval in requested_by_pair_interval})
        requested_timestamps = sorted({
            value for values in requested_by_pair_interval.values() for value in values
        })
        if len(pairs) > 3 or len(requested_timestamps) > 50_000:
            raise ValueError("Backfill checkpoint verification batch exceeds its bounded query limit.")
        statement = select(
            market_events.c.pair,
            market_events.c.event_timestamp_ms,
            market_events.c.source,
            market_events.c.payload,
        ).where(
            market_events.c.pair.in_(pairs),
            market_events.c.event_type == "candle",
            market_events.c.payload["interval"].as_string().in_(intervals),
            market_events.c.event_timestamp_ms.in_(requested_timestamps),
            or_(
                market_events.c.source == "rest_historical",
                market_events.c.payload["is_closed"].as_boolean().is_(True),
            ),
        )
        method = "get_persisted_candle_timestamp_sets"
        read_started = time.perf_counter()
        try:
            async with self._timed_read_connection(method) as connection:
                if self.engine.dialect.name == "postgresql":
                    await self._set_read_statement_timeout(
                        method, connection, CANDLE_COVERAGE_QUERY_TIMEOUT_MS
                    )
                rows = await self._execute_read_rows(method, connection, statement)
        except Exception as exc:
            self._record_read_timing(method, read_started, error=exc)
            raise
        persisted = {key: set() for key in requested_by_pair_interval}
        for row in rows:
            key = (str(row["pair"]).lower(), str(row["payload"].get("interval", "")))
            if key in persisted:
                persisted[key].add(int(row["event_timestamp_ms"]))
        self._record_read_timing(method, read_started, rows=len(rows))
        return persisted

    async def get_persisted_candle_timestamps(
        self,
        *,
        pair: str,
        interval: str,
        timestamps_ms: list[int],
    ) -> set[int]:
        """Return exact persisted closed-candle timestamps for a pair/timeframe."""
        normalized_pair = pair.strip().lower()
        if not normalized_pair:
            raise ValueError("A market pair is required.")
        if interval not in {"1min", "5min", "15min"}:
            raise ValueError("Unsupported candle interval.")
        requested = sorted({int(value) for value in timestamps_ms})
        if not requested:
            return set()

        statement = select(
            market_events.c.event_timestamp_ms,
            market_events.c.source,
            market_events.c.payload,
        ).where(
            market_events.c.pair == normalized_pair,
            market_events.c.event_type == "candle",
            market_events.c.event_timestamp_ms.in_(requested),
        )
        method = "get_persisted_candle_timestamps"
        read_started = time.perf_counter()
        try:
            async with self._timed_read_connection(method) as connection:
                rows = await self._execute_read_rows(
                    method, connection, statement
                )
        except Exception as exc:
            self._record_read_timing(method, read_started, error=exc)
            raise

        persisted: set[int] = set()
        for row in rows:
            payload = row["payload"]
            if payload.get("interval") != interval:
                continue
            if (
                row["source"] != "rest_historical"
                and payload.get("is_closed") is not True
            ):
                continue
            persisted.add(int(row["event_timestamp_ms"]))
        self._record_read_timing(method, read_started, rows=len(rows))
        return persisted


    async def list_historical_candle_archive_page(
        self,
        *,
        pair: str,
        interval: str,
        start_timestamp_ms: int,
        end_timestamp_ms: int,
        limit: int = 500,
        cursor: tuple[int, int, str] | None = None,
        statement_timeout_ms: int = CANDLE_COVERAGE_QUERY_TIMEOUT_MS,
    ) -> list[NormalizedMarketEvent]:
        """Return a bounded keyset page of every historical REST candle revision.

        Unlike the strategy history readers, this archive query deliberately does
        not collapse revisions: every source event is preserved in the archive.
        Ordering is stable and cursor-safe across timestamp/received_at/event_id.
        """
        normalized_pair = pair.strip().lower()
        if not normalized_pair or len(normalized_pair) > 40:
            raise ValueError("Archive pair is invalid.")
        if interval not in {"1min", "5min", "15min"}:
            raise ValueError("Unsupported archive candle interval.")
        if start_timestamp_ms < 0 or end_timestamp_ms <= start_timestamp_ms:
            raise ValueError("Archive UTC timestamp range is invalid.")
        if not 1 <= limit <= 1000:
            raise ValueError("Archive page limit must be between 1 and 1000.")
        if not 1 <= statement_timeout_ms <= 120000:
            raise ValueError("Archive statement timeout must be between 1 and 120000 ms.")
        if cursor is not None:
            if (
                len(cursor) != 3
                or int(cursor[0]) < start_timestamp_ms
                or int(cursor[0]) >= end_timestamp_ms
                or int(cursor[1]) < 0
                or not str(cursor[2])
            ):
                raise ValueError("Archive cursor is invalid.")

        filters = [
            market_events.c.exchange == "bitbank",
            market_events.c.pair == normalized_pair,
            market_events.c.event_type == "candle",
            market_events.c.source == "rest_historical",
            market_events.c.payload["interval"].as_string() == interval,
            market_events.c.event_timestamp_ms >= start_timestamp_ms,
            market_events.c.event_timestamp_ms < end_timestamp_ms,
        ]
        statement = select(market_events).where(*filters)
        if cursor is not None:
            statement = statement.where(
                tuple_(
                    market_events.c.event_timestamp_ms,
                    market_events.c.received_at_ms,
                    market_events.c.event_id,
                ) > tuple_(int(cursor[0]), int(cursor[1]), str(cursor[2]))
            )
        statement = statement.order_by(
            market_events.c.event_timestamp_ms.asc(),
            market_events.c.received_at_ms.asc(),
            market_events.c.event_id.asc(),
        ).limit(limit)

        method = "list_historical_candle_archive_page"
        read_started = time.perf_counter()
        try:
            async with self._timed_read_connection(
                method, transactional=True
            ) as connection:
                if self.engine.dialect.name == "postgresql":
                    # One page is a read-only, bounded snapshot. SET TRANSACTION must
                    # precede the statement-timeout query so the transaction stays read-only.
                    await self._execute_read_statement(
                        method, connection, text("SET TRANSACTION READ ONLY")
                    )
                    await self._set_read_statement_timeout(
                        method, connection, statement_timeout_ms
                    )
                rows = await self._execute_read_rows(method, connection, statement)
                events = [
                    NormalizedMarketEvent.model_validate(dict(row))
                    for row in rows
                ]
        except Exception as exc:
            self._record_read_timing(method, read_started, error=exc)
            raise
        self._record_read_timing(method, read_started, rows=len(rows))
        return events



    async def list_historical_candle_archive_inventory(
        self,
        *,
        start_timestamp_ms: int,
        end_timestamp_ms: int,
        pair: str | None = None,
        limit: int = 1000,
        statement_timeout_ms: int = CANDLE_COVERAGE_QUERY_TIMEOUT_MS,
    ) -> list[dict[str, Any]]:
        """Return a bounded read-only partition inventory for the initial R2 scope.

        The payload byte estimate is the UTF-8-ish textual representation length
        of the JSON payload in the database. It is not a compressed object-size
        prediction and is used only for capacity planning.
        """
        day_ms = 86_400_000
        if start_timestamp_ms < 0 or end_timestamp_ms <= start_timestamp_ms:
            raise ValueError("Archive inventory timestamp range is invalid.")
        if end_timestamp_ms - start_timestamp_ms > 31 * day_ms:
            raise ValueError("Archive inventory range cannot exceed 31 days.")
        if not 1 <= limit <= 1000:
            raise ValueError("Archive inventory limit must be between 1 and 1000.")
        if not 1 <= statement_timeout_ms <= 120000:
            raise ValueError("Archive inventory statement timeout is invalid.")
        normalized_pair = pair.strip().lower() if pair else None
        if normalized_pair is not None and (
            not normalized_pair or len(normalized_pair) > 40
        ):
            raise ValueError("Archive inventory pair is invalid.")

        interval_value = market_events.c.payload["interval"].as_string()
        utc_day_bucket = func.floor(
            market_events.c.event_timestamp_ms / day_ms
        ).label("utc_day_bucket")
        payload_bytes = func.sum(
            func.length(cast(market_events.c.payload, String))
        ).label("payload_text_bytes_estimate")
        statement = (
            select(
                market_events.c.pair,
                interval_value.label("interval"),
                utc_day_bucket,
                func.count().label("source_row_count"),
                payload_bytes,
            )
            .where(
                market_events.c.exchange == "bitbank",
                market_events.c.event_type == "candle",
                market_events.c.source == "rest_historical",
                interval_value.in_(("1min", "5min", "15min")),
                market_events.c.event_timestamp_ms >= start_timestamp_ms,
                market_events.c.event_timestamp_ms < end_timestamp_ms,
                *(
                    [market_events.c.pair == normalized_pair]
                    if normalized_pair is not None else []
                ),
            )
            .group_by(
                market_events.c.pair,
                interval_value,
                utc_day_bucket,
            )
            .order_by(
                utc_day_bucket.asc(),
                market_events.c.pair.asc(),
                interval_value.asc(),
            )
            .limit(limit)
        )
        method = "list_historical_candle_archive_inventory"
        read_started = time.perf_counter()
        try:
            async with self._timed_read_connection(
                method, transactional=True
            ) as connection:
                if self.engine.dialect.name == "postgresql":
                    await self._execute_read_statement(
                        method, connection, text("SET TRANSACTION READ ONLY")
                    )
                    await self._set_read_statement_timeout(
                        method, connection, statement_timeout_ms
                    )
                rows = await self._execute_read_rows(
                    method, connection, statement, mappings=False
                )
        except Exception as exc:
            self._record_read_timing(method, read_started, error=exc)
            raise
        inventory = [
            {
                "pair": str(row.pair),
                "interval": str(row.interval),
                "event_date_utc": datetime.fromtimestamp(
                    int(row.utc_day_bucket) * day_ms / 1000,
                    tz=timezone.utc,
                ).date().isoformat(),
                "source_row_count": int(row.source_row_count),
                "payload_text_bytes_estimate": int(
                    row.payload_text_bytes_estimate or 0
                ),
            }
            for row in rows
        ]
        self._record_read_timing(method, read_started, rows=len(rows))
        return inventory

    async def close(self) -> None:
        if self._pool_event_target is not None:
            for event_name, listener in self._pool_event_listeners.items():
                if sqlalchemy_event.contains(self._pool_event_target, event_name, listener):
                    sqlalchemy_event.remove(self._pool_event_target, event_name, listener)
            self._pool_event_target = None
        if self._owns_engine:
            await self.engine.dispose()
