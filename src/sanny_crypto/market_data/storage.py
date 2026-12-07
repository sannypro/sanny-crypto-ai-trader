"""Async SQL storage for normalized market events (SQLite or PostgreSQL)."""

from typing import Any

from sqlalchemy import BigInteger, Column, Index, JSON, MetaData, String, Table, func, or_, select, text
from sqlalchemy.dialects.postgresql import distinct_on, insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from sanny_crypto.database import create_database_engine, initialize_metadata

from sanny_crypto.market_data.models import NormalizedMarketEvent


CANDLE_COVERAGE_QUERY_TIMEOUT_MS = 15_000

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
    """Build a narrow latest-revision selector, then fetch full candle rows.

    Keeping JSON payload columns out of the DISTINCT ON sort reduces sort width
    and temporary I/O while preserving the same newest-revision selection.
    """
    latest_revisions = (
        select(
            market_events.c.event_id,
            market_events.c.event_timestamp_ms,
        )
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
        .subquery("latest_candle_revisions")
    )
    return (
        select(market_events)
        .join(latest_revisions, market_events.c.event_id == latest_revisions.c.event_id)
        .order_by(latest_revisions.c.event_timestamp_ms.desc())
    )


class SQLAlchemyMarketEventRepository:
    """Append-only event repository with event-ID conflict protection."""

    def __init__(self, database_url: str, *, engine: AsyncEngine | None = None) -> None:
        self.engine = engine or create_database_engine(database_url)
        self._owns_engine = engine is None

    async def initialize(self) -> None:
        async with self.engine.begin() as connection:
            await initialize_metadata(connection, metadata)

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
        async with self.engine.begin() as connection:
            if self.engine.dialect.name == "postgresql":
                # The batched coverage scan spans several pairs and historical days.
                # Bound it just like candle-history reads so it cannot monopolize the
                # single Supavisor session indefinitely during refresh/scheduler overlap.
                await connection.execute(
                    text("SELECT set_config('statement_timeout', :timeout, true)"),
                    {"timeout": f"{statement_timeout_ms}ms"},
                )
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

    async def get_candle_readiness_summary(
        self,
        *,
        pair: str,
        now_ms: int,
        required_counts: dict[str, int],
    ) -> dict[str, dict[str, int | None]] | None:
        """Summarize latest closed candle history in PostgreSQL without exporting rows."""
        if self.engine.dialect.name != "postgresql":
            return None
        normalized_pair = pair.strip().lower()
        expected = {"1min", "5min", "15min"}
        if set(required_counts) != expected or any(
            not 1 <= int(count) <= 12_000 for count in required_counts.values()
        ):
            raise ValueError("Candle readiness counts must cover all supported intervals.")
        statement = text(r"""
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
                      AND (
                          source = 'rest_historical'
                          OR payload->>'is_closed' = 'true'
                      )
                    ORDER BY event_timestamp_ms DESC, received_at_ms DESC, event_id DESC
                    LIMIT c.required_count
                ) m
            ),
            parsed AS (
                SELECT *,
                    CASE
                        WHEN payload->>'timestamp' ~ '^-?[0-9]+        self,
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
        async with self.engine.connect() as connection:
            if statement_timeout_ms is not None and self.engine.dialect.name == "postgresql":
                # Keep an unexpectedly slow readiness query from monopolizing the
                # app's single Supavisor session. SET LOCAL is scoped to this
                # transaction and is automatically reset when the connection closes.
                await connection.execute(
                    text("SELECT set_config('statement_timeout', :timeout, true)"),
                    {"timeout": f"{statement_timeout_ms}ms"},
                )
            rows = (await connection.execute(statement)).mappings().all()
        return [NormalizedMarketEvent.model_validate(dict(row)) for row in rows]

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
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()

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
        return persisted

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()

                        THEN (payload->>'timestamp')::bigint
                    END AS candle_ts,
                    CASE
                        WHEN payload->>'open' ~ '^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?        self,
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
        async with self.engine.connect() as connection:
            if statement_timeout_ms is not None and self.engine.dialect.name == "postgresql":
                # Keep an unexpectedly slow readiness query from monopolizing the
                # app's single Supavisor session. SET LOCAL is scoped to this
                # transaction and is automatically reset when the connection closes.
                await connection.execute(
                    text("SELECT set_config('statement_timeout', :timeout, true)"),
                    {"timeout": f"{statement_timeout_ms}ms"},
                )
            rows = (await connection.execute(statement)).mappings().all()
        return [NormalizedMarketEvent.model_validate(dict(row)) for row in rows]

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
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()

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
        return persisted

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()

                        THEN (payload->>'open')::numeric
                    END AS open_value,
                    CASE
                        WHEN payload->>'high' ~ '^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?        self,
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
        async with self.engine.connect() as connection:
            if statement_timeout_ms is not None and self.engine.dialect.name == "postgresql":
                # Keep an unexpectedly slow readiness query from monopolizing the
                # app's single Supavisor session. SET LOCAL is scoped to this
                # transaction and is automatically reset when the connection closes.
                await connection.execute(
                    text("SELECT set_config('statement_timeout', :timeout, true)"),
                    {"timeout": f"{statement_timeout_ms}ms"},
                )
            rows = (await connection.execute(statement)).mappings().all()
        return [NormalizedMarketEvent.model_validate(dict(row)) for row in rows]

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
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()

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
        return persisted

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()

                        THEN (payload->>'high')::numeric
                    END AS high_value,
                    CASE
                        WHEN payload->>'low' ~ '^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?        self,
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
        async with self.engine.connect() as connection:
            if statement_timeout_ms is not None and self.engine.dialect.name == "postgresql":
                # Keep an unexpectedly slow readiness query from monopolizing the
                # app's single Supavisor session. SET LOCAL is scoped to this
                # transaction and is automatically reset when the connection closes.
                await connection.execute(
                    text("SELECT set_config('statement_timeout', :timeout, true)"),
                    {"timeout": f"{statement_timeout_ms}ms"},
                )
            rows = (await connection.execute(statement)).mappings().all()
        return [NormalizedMarketEvent.model_validate(dict(row)) for row in rows]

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
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()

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
        return persisted

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()

                        THEN (payload->>'low')::numeric
                    END AS low_value,
                    CASE
                        WHEN payload->>'close' ~ '^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?        self,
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
        async with self.engine.connect() as connection:
            if statement_timeout_ms is not None and self.engine.dialect.name == "postgresql":
                # Keep an unexpectedly slow readiness query from monopolizing the
                # app's single Supavisor session. SET LOCAL is scoped to this
                # transaction and is automatically reset when the connection closes.
                await connection.execute(
                    text("SELECT set_config('statement_timeout', :timeout, true)"),
                    {"timeout": f"{statement_timeout_ms}ms"},
                )
            rows = (await connection.execute(statement)).mappings().all()
        return [NormalizedMarketEvent.model_validate(dict(row)) for row in rows]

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
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()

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
        return persisted

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()

                        THEN (payload->>'close')::numeric
                    END AS close_value,
                    CASE
                        WHEN payload->>'volume' ~ '^[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?        self,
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
        async with self.engine.connect() as connection:
            if statement_timeout_ms is not None and self.engine.dialect.name == "postgresql":
                # Keep an unexpectedly slow readiness query from monopolizing the
                # app's single Supavisor session. SET LOCAL is scoped to this
                # transaction and is automatically reset when the connection closes.
                await connection.execute(
                    text("SELECT set_config('statement_timeout', :timeout, true)"),
                    {"timeout": f"{statement_timeout_ms}ms"},
                )
            rows = (await connection.execute(statement)).mappings().all()
        return [NormalizedMarketEvent.model_validate(dict(row)) for row in rows]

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
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()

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
        return persisted

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()

                        THEN (payload->>'volume')::numeric
                    END AS volume_value
                FROM selected
            ),
            classified AS (
                SELECT *,
                    COALESCE(
                        payload->>'pair' = pair
                        AND payload->>'interval' = interval_name
                        AND candle_ts IS NOT NULL AND candle_ts >= 0
                        AND open_value > 0 AND high_value > 0
                        AND low_value > 0 AND close_value > 0
                        AND volume_value >= 0,
                        false
                    ) AS model_valid,
                    COALESCE(
                        CASE
                            WHEN source = 'rest_historical'
                            THEN candle_ts + interval_ms <= now_ms
                            ELSE payload->>'is_closed' = 'true'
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
            ordered AS (
                SELECT interval_name, interval_ms, candle_ts,
                       lag(candle_ts) OVER (
                           PARTITION BY interval_name ORDER BY candle_ts
                       ) AS previous_ts
                FROM classified
                WHERE model_valid AND closed_valid
            ),
            gap_stats AS (
                SELECT interval_name,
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
            ),
            aggregate_stats AS (
                SELECT interval_name,
                    count(*) FILTER (
                        WHERE model_valid AND closed_valid
                    ) AS candle_count,
                    min(candle_ts) FILTER (
                        WHERE model_valid AND closed_valid
                    ) AS first_ts,
                    max(candle_ts) FILTER (
                        WHERE model_valid AND closed_valid
                    ) AS last_ts,
                    count(*) FILTER (
                        WHERE NOT model_valid OR NOT closed_valid
                    ) AS invalid_or_unclosed_count,
                    count(*) FILTER (
                        WHERE model_valid AND closed_valid AND NOT ohlc_valid
                    ) AS invalid_ohlc_count
                FROM classified
                GROUP BY interval_name
            )
            SELECT c.interval_name, c.interval_ms, c.required_count,
                   coalesce(a.candle_count, 0) AS candle_count,
                   a.first_ts, a.last_ts,
                   coalesce(a.invalid_or_unclosed_count, 0) AS invalid_or_unclosed_count,
                   coalesce(a.invalid_ohlc_count, 0) AS invalid_ohlc_count,
                   coalesce(g.gap_count, 0) AS gap_count,
                   coalesce(g.non_monotonic_count, 0) AS non_monotonic_count
            FROM interval_config c
            LEFT JOIN aggregate_stats a USING (interval_name)
            LEFT JOIN gap_stats g USING (interval_name)
            ORDER BY c.interval_ms
        """)
        async with self.engine.connect() as connection:
            rows = (
                await connection.execute(
                    statement,
                    {
                        "pair": normalized_pair,
                        "now_ms": int(now_ms),
                        "one_required": int(required_counts["1min"]),
                        "five_required": int(required_counts["5min"]),
                        "fifteen_required": int(required_counts["15min"]),
                    },
                )
            ).mappings().all()
        return {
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
        async with self.engine.connect() as connection:
            if statement_timeout_ms is not None and self.engine.dialect.name == "postgresql":
                # Keep an unexpectedly slow readiness query from monopolizing the
                # app's single Supavisor session. SET LOCAL is scoped to this
                # transaction and is automatically reset when the connection closes.
                await connection.execute(
                    text("SELECT set_config('statement_timeout', :timeout, true)"),
                    {"timeout": f"{statement_timeout_ms}ms"},
                )
            rows = (await connection.execute(statement)).mappings().all()
        return [NormalizedMarketEvent.model_validate(dict(row)) for row in rows]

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
        async with self.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()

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
        return persisted

    async def close(self) -> None:
        if self._owns_engine:
            await self.engine.dispose()
