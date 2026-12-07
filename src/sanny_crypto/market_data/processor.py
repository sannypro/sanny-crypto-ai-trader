"""Central market-data ingestion and quality-control pipeline."""

import asyncio
import time
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from typing import Any, Protocol

from sanny_crypto.exchange.bitbank.models import Candle, OrderBook, Ticker, Transaction
from sanny_crypto.exchange.bitbank.stream import PublicStreamEvent
from sanny_crypto.market_data.aggregation import CandleAggregator
from sanny_crypto.market_data.models import IngestSummary, NormalizedMarketEvent
from sanny_crypto.market_data.normalization import (
    candle_event,
    order_book_event,
    ticker_event,
    trade_event,
)
from sanny_crypto.market_data.quality import DataQualityGate


HISTORICAL_CANDLE_ID_CACHE_CAPACITY = 500_000
HISTORICAL_CANDLE_ID_CACHE_WINDOW_MS = 60 * 60 * 1000


class MarketEventRepository(Protocol):
    async def append_event(self, event: NormalizedMarketEvent) -> bool: ...

    async def append_events(self, events: list[NormalizedMarketEvent]) -> int: ...

    async def append_events_with_ids(
        self, events: list[NormalizedMarketEvent]
    ) -> set[str]: ...

    async def list_events(
        self,
        *,
        limit: int = 100,
        pair: str | None = None,
        event_type: str | None = None,
    ) -> list[NormalizedMarketEvent]: ...


class MarketDataProcessor:
    """Single ingestion path for REST snapshots and streaming market events."""

    def __init__(
        self,
        repository: MarketEventRepository,
        *,
        quality_gate: DataQualityGate | None = None,
        candle_aggregator: CandleAggregator | None = None,
    ) -> None:
        self.repository = repository
        self.quality_gate = quality_gate or DataQualityGate()
        self.candle_aggregator = candle_aggregator or CandleAggregator()
        # Render's shared PostgreSQL engine uses a small connection pool.
        # Serialize market-data writes so candle batches cannot starve live
        # Socket.IO writes, scheduler work, or dashboard reads.
        self._write_semaphore = asyncio.Semaphore(1)
        # The REST candle refresh re-reads a rolling one-hour window. Keep a
        # separate bounded cache for those immutable IDs so the shared
        # 100k quality-gate cache can continue serving live ticker/trade events.
        self._recent_historical_candle_ids: OrderedDict[str, None] = OrderedDict()
        self._historical_candle_id_cache_capacity = HISTORICAL_CANDLE_ID_CACHE_CAPACITY
        self.metrics: Counter[str] = Counter()
        self._stream_timing_window: Counter[str] = Counter()

    def _record_stream_timing(self, prefix: str, phase: str, duration_ms: int) -> None:
        key = f"{prefix}_{phase}"
        for metrics in (self.metrics, self._stream_timing_window):
            metrics[f"{key}_count"] += 1
            metrics[f"{key}_total_ms"] += duration_ms
            metrics[f"{key}_max_ms"] = max(
                metrics[f"{key}_max_ms"], duration_ms
            )

    def drain_stream_timing_window(self) -> dict[str, int]:
        """Return and reset stream and repository write timings since the last health snapshot."""
        snapshot = dict(self._stream_timing_window)
        self._stream_timing_window.clear()
        drain_repository = getattr(self.repository, "drain_write_timing_window", None)
        if callable(drain_repository):
            snapshot.update(drain_repository())
        drain_pool = getattr(self.repository, "drain_pool_lifecycle_window", None)
        if callable(drain_pool):
            snapshot.update(drain_pool())
        drain_reads = getattr(self.repository, "drain_read_timing_window", None)
        if callable(drain_reads):
            snapshot.update(drain_reads())
        return snapshot

    def _is_recent_historical_candle(
        self, event: NormalizedMarketEvent, *, now_ms: int
    ) -> bool:
        return (
            event.event_type == "candle"
            and event.source == "rest_historical"
            and event.event_timestamp_ms >= now_ms - HISTORICAL_CANDLE_ID_CACHE_WINDOW_MS
        )

    def _has_recent_historical_candle(
        self, event: NormalizedMarketEvent, *, now_ms: int
    ) -> bool:
        if not self._is_recent_historical_candle(event, now_ms=now_ms):
            return False
        if event.event_id not in self._recent_historical_candle_ids:
            return False
        self._recent_historical_candle_ids.move_to_end(event.event_id)
        return True

    def _remember_recent_historical_candle(
        self, event: NormalizedMarketEvent, *, now_ms: int
    ) -> None:
        if not self._is_recent_historical_candle(event, now_ms=now_ms):
            return
        self._recent_historical_candle_ids[event.event_id] = None
        self._recent_historical_candle_ids.move_to_end(event.event_id)
        while len(self._recent_historical_candle_ids) > self._historical_candle_id_cache_capacity:
            self._recent_historical_candle_ids.popitem(last=False)

    async def ingest_event(
        self,
        event: NormalizedMarketEvent,
        *,
        now_ms: int | None = None,
        metrics_prefix: str | None = None,
    ) -> str:
        clock = now_ms
        if clock is None:
            clock = int(datetime.now(timezone.utc).timestamp() * 1000)

        # Validate and persist under the same lock. Quality-gate state is
        # committed only after the repository confirms the event is persisted
        # or already exists, so a failed write remains safely retryable.
        lock_wait_started = time.monotonic()
        async with self._write_semaphore:
            if metrics_prefix:
                self._record_stream_timing(
                    metrics_prefix, "lock_wait",
                    round((time.monotonic() - lock_wait_started) * 1000),
                )
            if self._has_recent_historical_candle(event, now_ms=clock):
                self.metrics["duplicate"] += 1
                return "duplicate"
            decision = self.quality_gate.check(event, now_ms=clock, commit=False)
            if decision.status != "accepted":
                self.metrics[decision.status] += 1
                if decision.status == "duplicate":
                    self._remember_recent_historical_candle(event, now_ms=clock)
                return decision.status
            repository_started = time.monotonic()
            inserted = await self.repository.append_event(event)
            if metrics_prefix:
                self._record_stream_timing(
                    metrics_prefix, "repository_write",
                    round((time.monotonic() - repository_started) * 1000),
                )
            self.quality_gate.commit(event)
            self._remember_recent_historical_candle(event, now_ms=clock)

        if not inserted:
            self.metrics["duplicate"] += 1
            return "duplicate"
        self.metrics["accepted"] += 1
        return "accepted"

    async def ingest_ticker(
        self,
        ticker: Ticker,
        *,
        source: str = "rest",
        received_at_ms: int | None = None,
    ) -> str:
        event = ticker_event(ticker, source=source, received_at_ms=received_at_ms)
        return await self.ingest_event(event)

    async def ingest_order_book(
        self,
        order_book: OrderBook,
        *,
        source: str = "rest",
        received_at_ms: int | None = None,
    ) -> str:
        event = order_book_event(order_book, source=source, received_at_ms=received_at_ms)
        return await self.ingest_event(event)

    async def ingest_candles(
        self,
        candles: list[Candle],
        *,
        source: str = "rest_historical",
        received_at_ms: int | None = None,
    ) -> IngestSummary:
        summary = IngestSummary()
        clock = (
            received_at_ms
            if received_at_ms is not None
            else int(datetime.now(timezone.utc).timestamp() * 1000)
        )
        accepted_events: list[NormalizedMarketEvent] = []
        batch_seen: set[str] = set()

        lock_wait_started = time.monotonic()
        await self._write_semaphore.acquire()
        summary.write_lock_wait_ms = round(
            (time.monotonic() - lock_wait_started) * 1000
        )
        try:
            for candle in sorted(candles, key=lambda item: item.timestamp):
                event = candle_event(
                    candle, source=source, received_at_ms=received_at_ms
                )
                if event.event_id in batch_seen:
                    self.metrics["duplicate"] += 1
                    self._add_result(summary, "duplicate")
                    continue
                if self._has_recent_historical_candle(event, now_ms=clock):
                    batch_seen.add(event.event_id)
                    self.metrics["duplicate"] += 1
                    self._add_result(summary, "duplicate")
                    continue
                decision = self.quality_gate.check(
                    event, now_ms=clock, commit=False
                )
                if decision.status != "accepted":
                    self.metrics[decision.status] += 1
                    self._add_result(summary, decision.status)
                    if decision.status == "duplicate":
                        self._remember_recent_historical_candle(event, now_ms=clock)
                    continue
                batch_seen.add(event.event_id)
                accepted_events.append(event)

            if not accepted_events:
                return summary

            append_many = getattr(self.repository, "append_events", None)
            if callable(append_many):
                persist_started = time.monotonic()
                try:
                    inserted = await append_many(accepted_events)
                finally:
                    summary.repository_write_ms = round(
                        (time.monotonic() - persist_started) * 1000
                    )
                for event in accepted_events:
                    self.quality_gate.commit(event)
                    self._remember_recent_historical_candle(event, now_ms=clock)
                duplicates = len(accepted_events) - inserted
                summary.accepted += inserted
                summary.duplicates += duplicates
                self.metrics["accepted"] += inserted
                self.metrics["duplicate"] += duplicates
                return summary

            # Compatibility fallback for repositories implementing only append_event.
            for event in accepted_events:
                persist_started = time.monotonic()
                try:
                    inserted = await self.repository.append_event(event)
                finally:
                    summary.repository_write_ms += round(
                        (time.monotonic() - persist_started) * 1000
                    )
                self.quality_gate.commit(event)
                self._remember_recent_historical_candle(event, now_ms=clock)
                result = "accepted" if inserted else "duplicate"
                self._add_result(summary, result)
                self.metrics[result] += 1
            return summary
        finally:
            self._write_semaphore.release()

    async def ingest_transactions(
        self,
        pair: str,
        transactions: list[Transaction],
        *,
        source: str = "rest",
        received_at_ms: int | None = None,
        metrics_prefix: str | None = None,
    ) -> IngestSummary:
        ordered = sorted(
            transactions,
            key=lambda item: (item.executed_at, item.transaction_id),
        )
        summary = IngestSummary()
        append_batch = getattr(self.repository, "append_events_with_ids", None)
        if not callable(append_batch):
            for transaction in ordered:
                result = await self._ingest_trade(
                    pair,
                    transaction,
                    source=source,
                    received_at_ms=received_at_ms,
                )
                self._add_result(summary, result)
            return summary

        # Evaluate freshness against when the exchange message reached us, not
        # when a queued event eventually gets its turn in the single-writer queue.
        clock = (
            received_at_ms
            if received_at_ms is not None
            else int(datetime.now(timezone.utc).timestamp() * 1000)
        )
        accepted: list[tuple[NormalizedMarketEvent, Transaction]] = []
        batch_seen: set[str] = set()
        lock_wait_started = time.monotonic()
        async with self._write_semaphore:
            if metrics_prefix:
                self._record_stream_timing(
                    metrics_prefix, "lock_wait",
                    round((time.monotonic() - lock_wait_started) * 1000),
                )
            for transaction in ordered:
                event = trade_event(
                    pair, transaction, source=source,
                    received_at_ms=received_at_ms,
                )
                if event.event_id in batch_seen:
                    self.metrics["duplicate"] += 1
                    self._add_result(summary, "duplicate")
                    continue
                decision = self.quality_gate.check(
                    event, now_ms=clock, commit=False
                )
                if decision.status != "accepted":
                    self.metrics[decision.status] += 1
                    self._add_result(summary, decision.status)
                    continue
                batch_seen.add(event.event_id)
                accepted.append((event, transaction))

            if not accepted:
                return summary

            repository_started = time.monotonic()
            inserted_ids = await append_batch([event for event, _ in accepted])
            if metrics_prefix:
                self._record_stream_timing(
                    metrics_prefix, "repository_write",
                    round((time.monotonic() - repository_started) * 1000),
                )
            # A successful batch means every accepted ID is now either newly
            # persisted or already present in the append-only event table.
            for event, _ in accepted:
                self.quality_gate.commit(event)

        for event, transaction in accepted:
            if event.event_id not in inserted_ids:
                self.metrics["duplicate"] += 1
                self._add_result(summary, "duplicate")
                continue

            self.metrics["accepted"] += 1
            self._add_result(summary, "accepted")
            candles = self.candle_aggregator.add_trade(
                pair=pair,
                price=transaction.price,
                amount=transaction.amount,
                timestamp_ms=transaction.executed_at,
            )
            for candle in candles:
                # Only closed aggregate bars belong in historical research.
                if not candle.is_closed:
                    self.metrics["unclosed_candle_updates_skipped"] += 1
                    continue
                candle_event = NormalizedMarketEvent(
                    event_id=candle_event_id(candle),
                    exchange=candle.exchange,
                    pair=candle.pair,
                    event_type="candle",
                    source="aggregated_trade",
                    event_timestamp_ms=candle.timestamp,
                    received_at_ms=(
                        received_at_ms
                        if received_at_ms is not None
                        else int(datetime.now(timezone.utc).timestamp() * 1000)
                    ),
                    payload=candle.model_dump(mode="json"),
                )
                candle_result = await self.ingest_event(candle_event)
                if candle_result == "accepted":
                    self.metrics["aggregated_candle_updates"] += 1
        return summary

    async def _ingest_trade(
        self,
        pair: str,
        transaction: Transaction,
        *,
        source: str,
        received_at_ms: int | None,
    ) -> str:
        result = await self.ingest_event(
            trade_event(pair, transaction, source=source, received_at_ms=received_at_ms),
            now_ms=received_at_ms,
        )
        if result != "accepted":
            return result

        candles = self.candle_aggregator.add_trade(
            pair=pair,
            price=transaction.price,
            amount=transaction.amount,
            timestamp_ms=transaction.executed_at,
        )
        for candle in candles:
            # Do not persist every in-progress revision; only closed bars belong
            # in historical research and backtest datasets.
            if not candle.is_closed:
                self.metrics["unclosed_candle_updates_skipped"] += 1
                continue
            event = NormalizedMarketEvent(
                event_id=candle_event_id(candle),
                exchange=candle.exchange,
                pair=candle.pair,
                event_type="candle",
                source="aggregated_trade",
                event_timestamp_ms=candle.timestamp,
                received_at_ms=(
                    received_at_ms
                    if received_at_ms is not None
                    else int(datetime.now(timezone.utc).timestamp() * 1000)
                ),
                payload=candle.model_dump(mode="json"),
            )
            candle_result = await self.ingest_event(event)
            if candle_result == "accepted":
                self.metrics["aggregated_candle_updates"] += 1
        return result

    async def ingest_stream_event(self, stream_event: PublicStreamEvent) -> IngestSummary:
        summary = IngestSummary()
        if stream_event.channel == "ticker":
            ticker = Ticker.model_validate({"pair": stream_event.pair, **stream_event.data})
            result = await self.ingest_event(
                ticker_event(
                    ticker, source="socketio",
                    received_at_ms=stream_event.received_at_ms,
                ),
                metrics_prefix="stream_ticker",
            )
            self._add_result(summary, result)
            return summary

        transactions_data: Any = stream_event.data.get("transactions", [])
        if not isinstance(transactions_data, list):
            self.metrics["invalid_stream_payload"] += 1
            summary.out_of_order += 1
            return summary
        transactions = [Transaction.model_validate(item) for item in transactions_data]
        return await self.ingest_transactions(
            stream_event.pair,
            transactions,
            source="socketio",
            received_at_ms=stream_event.received_at_ms,
            metrics_prefix="stream_transaction",
        )

    async def ingest_transaction_events(
        self, stream_events: list[PublicStreamEvent]
    ) -> IngestSummary:
        """Persist a bounded FIFO group of transaction envelopes in one repository batch.

        Each trade keeps the receive timestamp of its own websocket envelope.
        Envelope order is preserved, and a local per-pair timestamp cursor keeps
        monotonicity checks correct before the batch is committed.
        """
        summary = IngestSummary()
        if not stream_events:
            return summary
        if any(item.channel != "transactions" for item in stream_events):
            raise ValueError("Transaction batch may contain only transaction events.")

        append_batch = getattr(self.repository, "append_events_with_ids", None)
        if not callable(append_batch):
            for stream_event in stream_events:
                result = await self.ingest_stream_event(stream_event)
                for field in (
                    "accepted", "duplicates", "stale",
                    "future_timestamp", "out_of_order",
                ):
                    setattr(
                        summary,
                        field,
                        getattr(summary, field) + getattr(result, field),
                    )
            return summary

        accepted: list[
            tuple[NormalizedMarketEvent, Transaction, str, int]
        ] = []
        batch_seen: set[str] = set()
        batch_last_timestamp: dict[tuple[str, str, str], int] = {}
        lock_wait_started = time.monotonic()

        async with self._write_semaphore:
            self._record_stream_timing(
                "stream_transaction",
                "lock_wait",
                round((time.monotonic() - lock_wait_started) * 1000),
            )
            for stream_event in stream_events:
                transactions_data: Any = stream_event.data.get("transactions", [])
                if not isinstance(transactions_data, list):
                    self.metrics["invalid_stream_payload"] += 1
                    self.metrics["out_of_order"] += 1
                    summary.out_of_order += 1
                    continue

                transactions = sorted(
                    (Transaction.model_validate(item) for item in transactions_data),
                    key=lambda item: (item.executed_at, item.transaction_id),
                )
                for transaction in transactions:
                    event = trade_event(
                        stream_event.pair,
                        transaction,
                        source="socketio",
                        received_at_ms=stream_event.received_at_ms,
                    )
                    if event.event_id in batch_seen:
                        self.metrics["duplicate"] += 1
                        self._add_result(summary, "duplicate")
                        continue

                    decision = self.quality_gate.check(
                        event,
                        now_ms=stream_event.received_at_ms,
                        commit=False,
                    )
                    if decision.status != "accepted":
                        self.metrics[decision.status] += 1
                        self._add_result(summary, decision.status)
                        continue

                    monotonic_key = (
                        event.exchange, event.pair, event.event_type
                    )
                    last_timestamp = batch_last_timestamp.get(monotonic_key)
                    if last_timestamp is None:
                        last_timestamp = self.quality_gate.last_timestamp_for(event)
                    if (
                        last_timestamp is not None
                        and event.event_timestamp_ms < last_timestamp
                    ):
                        self.metrics["out_of_order"] += 1
                        self._add_result(summary, "out_of_order")
                        continue

                    batch_seen.add(event.event_id)
                    batch_last_timestamp[monotonic_key] = max(
                        event.event_timestamp_ms, last_timestamp or 0
                    )
                    accepted.append((
                        event,
                        transaction,
                        stream_event.pair,
                        stream_event.received_at_ms,
                    ))

            if not accepted:
                return summary

            repository_started = time.monotonic()
            inserted_ids = await append_batch(
                [event for event, _, _, _ in accepted]
            )
            self._record_stream_timing(
                "stream_transaction",
                "repository_write",
                round((time.monotonic() - repository_started) * 1000),
            )
            # Commit quality state only after the entire repository batch succeeds.
            for event, _, _, _ in accepted:
                self.quality_gate.commit(event)

        for event, transaction, pair, received_at_ms in accepted:
            if event.event_id not in inserted_ids:
                self.metrics["duplicate"] += 1
                self._add_result(summary, "duplicate")
                continue

            self.metrics["accepted"] += 1
            self._add_result(summary, "accepted")
            candles = self.candle_aggregator.add_trade(
                pair=pair,
                price=transaction.price,
                amount=transaction.amount,
                timestamp_ms=transaction.executed_at,
            )
            for candle in candles:
                if not candle.is_closed:
                    self.metrics["unclosed_candle_updates_skipped"] += 1
                    continue
                candle_event = NormalizedMarketEvent(
                    event_id=candle_event_id(candle),
                    exchange=candle.exchange,
                    pair=candle.pair,
                    event_type="candle",
                    source="aggregated_trade",
                    event_timestamp_ms=candle.timestamp,
                    received_at_ms=received_at_ms,
                    payload=candle.model_dump(mode="json"),
                )
                candle_result = await self.ingest_event(candle_event)
                if candle_result == "accepted":
                    self.metrics["aggregated_candle_updates"] += 1

        return summary

    async def list_events(
        self,
        *,
        limit: int = 100,
        pair: str | None = None,
        event_type: str | None = None,
    ) -> list[NormalizedMarketEvent]:
        return await self.repository.list_events(limit=limit, pair=pair, event_type=event_type)

    def quality_status(self) -> dict[str, int]:
        return dict(self.metrics)

    @staticmethod
    def _add_result(summary: IngestSummary, result: str) -> None:
        if result == "accepted":
            summary.accepted += 1
        elif result == "duplicate":
            summary.duplicates += 1
        elif result == "stale":
            summary.stale += 1
        elif result == "future_timestamp":
            summary.future_timestamp += 1
        else:
            summary.out_of_order += 1


def candle_event_id(candle) -> str:
    """Stable event identity for an evolving aggregate candle revision."""
    import hashlib
    import json

    raw = json.dumps(
        candle.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
