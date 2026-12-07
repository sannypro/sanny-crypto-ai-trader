"""Optional Bitbank Socket.IO to market-data processor background worker."""

import asyncio
import logging
import time
from collections import Counter
from collections.abc import Callable

from sanny_crypto.config import Settings
from sanny_crypto.exchange.bitbank.stream import BitbankPublicStream, PublicStreamEvent
from sanny_crypto.market_data.processor import MarketDataProcessor


logger = logging.getLogger("uvicorn.error")
StreamFactory = Callable[[str], BitbankPublicStream]
STREAM_HEALTH_LOG_INTERVAL_SECONDS = 60.0


class BitbankStreamIngestor:
    """Reconnects a public stream and forwards events into the shared processor."""

    def __init__(
        self,
        settings: Settings,
        processor: MarketDataProcessor,
        *,
        stream_factory: StreamFactory = BitbankPublicStream,
        reconnect_delay_seconds: float = 5.0,
        shutdown_drain_timeout_seconds: float = 25.0,
    ) -> None:
        self.settings = settings
        self.processor = processor
        self.stream_factory = stream_factory
        self.reconnect_delay_seconds = max(0.5, reconnect_delay_seconds)
        self.shutdown_drain_timeout_seconds = max(
            0.1, float(shutdown_drain_timeout_seconds)
        )
        self.shutdown_drained_events = 0
        self.connected = False
        self.reconnect_count = 0
        self.events_received: Counter[str] = Counter()
        self.last_event_received_at_ms: dict[str, int] = {}
        self.last_event_timestamp_ms: dict[str, int] = {}
        self.ingest_failures: Counter[str] = Counter()
        self.events_processed: Counter[str] = Counter()
        self.processing_duration_ms_total: Counter[str] = Counter()
        self.processing_duration_ms_max: Counter[str] = Counter()
        self._service_window: Counter[str] = Counter()
        self.health_log_interval_seconds = STREAM_HEALTH_LOG_INTERVAL_SECONDS
        self._last_health_received: Counter[str] = Counter()
        self._last_health_processed: Counter[str] = Counter()
        self._last_health_queue_depths: dict[str, int] | None = None

    def _record_event(self, event: PublicStreamEvent) -> None:
        key = f"{event.channel}:{event.pair}"
        self.events_received[key] += 1
        self.last_event_received_at_ms[key] = event.received_at_ms
        timestamp = event.data.get("timestamp")
        if isinstance(timestamp, (int, float)):
            self.last_event_timestamp_ms[key] = int(timestamp)
        elif event.channel == "transactions":
            transactions = event.data.get("transactions", [])
            if isinstance(transactions, list):
                times = [
                    int(item["executed_at"])
                    for item in transactions
                    if isinstance(item, dict)
                    and isinstance(item.get("executed_at"), (int, float))
                ]
                if times:
                    self.last_event_timestamp_ms[key] = max(times)

    def _record_service_dequeue(
        self, event: PublicStreamEvent, *, now_ms: int | None = None
    ) -> None:
        """Record bounded queue residence and transaction envelope size metrics."""
        clock_ms = int(time.time() * 1000) if now_ms is None else now_ms
        queue_wait_ms = max(0, clock_ms - event.received_at_ms)
        prefix = event.channel
        self._service_window[f"{prefix}_queue_wait_count"] += 1
        self._service_window[f"{prefix}_queue_wait_total_ms"] += queue_wait_ms
        self._service_window[f"{prefix}_queue_wait_max_ms"] = max(
            self._service_window[f"{prefix}_queue_wait_max_ms"], queue_wait_ms
        )
        if event.channel == "transactions":
            transactions = event.data.get("transactions", [])
            if isinstance(transactions, list):
                record_count = len(transactions)
                if record_count == 0:
                    self._service_window["transactions_empty_envelopes"] += 1
            else:
                record_count = 0
                self._service_window["transactions_invalid_envelopes"] += 1
            self._service_window["transactions_envelopes"] += 1
            self._service_window["transactions_trade_records_total"] += record_count
            self._service_window["transactions_trade_records_max_per_envelope"] = max(
                self._service_window["transactions_trade_records_max_per_envelope"],
                record_count,
            )

    def _record_service_processing_duration(
        self, channel: str, duration_ms: int
    ) -> None:
        """Aggregate per-event service duration for the current health window."""
        self._service_window[f"{channel}_processing_count"] += 1
        self._service_window[f"{channel}_processing_total_ms"] += duration_ms
        self._service_window[f"{channel}_processing_max_ms"] = max(
            self._service_window[f"{channel}_processing_max_ms"], duration_ms
        )

    def _record_service_batch_processing_duration(
        self, channel: str, duration_ms: int, envelope_count: int
    ) -> None:
        """Record one batch duration and its amortized per-envelope service cost."""
        self._service_window[f"{channel}_processing_count"] += envelope_count
        self._service_window[f"{channel}_processing_total_ms"] += duration_ms
        self._service_window[f"{channel}_processing_max_ms"] = max(
            self._service_window[f"{channel}_processing_max_ms"], duration_ms
        )
        self._service_window[f"{channel}_batch_count"] += 1
        self._service_window[f"{channel}_batch_envelopes_total"] += envelope_count
        self._service_window[f"{channel}_batch_duration_total_ms"] += duration_ms
        self._service_window[f"{channel}_batch_duration_max_ms"] = max(
            self._service_window[f"{channel}_batch_duration_max_ms"], duration_ms
        )

    def _record_ingest_outcomes(self, channel: str, summary: object) -> None:
        """Aggregate bounded accepted/duplicate/rejected outcome counts."""
        for outcome in (
            "accepted",
            "duplicates",
            "stale",
            "future_timestamp",
            "out_of_order",
        ):
            value = max(0, int(getattr(summary, outcome, 0) or 0))
            self._service_window[f"{channel}_ingest_{outcome}"] += value

    async def _process_event_batch(self, events: list[PublicStreamEvent]) -> None:
        if not events:
            return
        for event in events:
            self._record_event(event)
            self._record_service_dequeue(event)
        channel = events[0].channel
        transaction_batch = (
            len(events) > 1
            and channel == "transactions"
            and all(event.channel == "transactions" for event in events)
        )
        processing_started = time.monotonic()
        try:
            if transaction_batch:
                batch_ingest = getattr(
                    self.processor, "ingest_transaction_events", None
                )
                if callable(batch_ingest):
                    summary = await batch_ingest(events)
                    self._record_ingest_outcomes(channel, summary)
                    self.events_processed[channel] += len(events)
                else:
                    for event in events:
                        summary = await self.processor.ingest_stream_event(event)
                        self._record_ingest_outcomes(channel, summary)
                        self.events_processed[channel] += 1
            else:
                for event in events:
                    summary = await self.processor.ingest_stream_event(event)
                    self._record_ingest_outcomes(event.channel, summary)
                    self.events_processed[event.channel] += 1
        except asyncio.CancelledError:
            raise
        except Exception:
            self.ingest_failures[channel] += len(events)
            self._service_window[f"{channel}_ingest_failures"] += len(events)
            logger.exception(
                "Bitbank stream event batch ingestion failed: channel=%s "
                "batch_size=%d first_pair=%s",
                channel,
                len(events),
                events[0].pair,
            )
        finally:
            duration_ms = round((time.monotonic() - processing_started) * 1000)
            self.processing_duration_ms_total[channel] += duration_ms
            self.processing_duration_ms_max[channel] = max(
                self.processing_duration_ms_max[channel], duration_ms
            )
            if transaction_batch:
                self._record_service_batch_processing_duration(
                    channel, duration_ms, len(events)
                )
            else:
                self._record_service_processing_duration(channel, duration_ms)

    async def _process_event_batch_safely(
        self, events: list[PublicStreamEvent]
    ) -> None:
        """Finish an already-dequeued batch before honoring worker cancellation."""
        batch_task = asyncio.create_task(self._process_event_batch(events))
        try:
            await asyncio.shield(batch_task)
        except asyncio.CancelledError:
            try:
                await batch_task
            except Exception:
                logger.exception(
                    "Bitbank stream batch failed while completing shutdown-safe processing"
                )
            raise

    async def _drain_pending_events(self, stream) -> None:
        """Stop the producer, then persist queued events within a bounded shutdown budget."""
        disconnect = getattr(stream, "disconnect", None)
        if callable(disconnect):
            try:
                await disconnect()
            except Exception:
                logger.exception(
                    "Bitbank stream disconnect failed before shutdown queue drain"
                )
        self.connected = False

        queue_size = getattr(stream, "queue_size", 0)
        pending = int(queue_size() if callable(queue_size) else queue_size or 0)
        if pending <= 0:
            return

        started = time.monotonic()
        deadline = started + self.shutdown_drain_timeout_seconds
        drained = 0
        timed_out = False
        logger.info(
            "Bitbank stream shutdown queue drain started: pending_events=%d timeout_seconds=%.1f",
            pending,
            self.shutdown_drain_timeout_seconds,
        )
        get_event_batch = getattr(stream, "get_event_batch", None)
        get_event = getattr(stream, "get_event", None)
        while pending > 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                timed_out = True
                break
            try:
                if callable(get_event_batch):
                    events = await asyncio.wait_for(
                        get_event_batch(), timeout=remaining
                    )
                elif callable(get_event):
                    events = [await asyncio.wait_for(get_event(), timeout=remaining)]
                else:
                    break
            except TimeoutError:
                timed_out = True
                break
            if not events:
                break
            await self._process_event_batch_safely(events)
            drained += len(events)
            queue_size = getattr(stream, "queue_size", 0)
            pending = int(queue_size() if callable(queue_size) else queue_size or 0)

        self.shutdown_drained_events += drained
        elapsed = time.monotonic() - started
        logger.info(
            "Bitbank stream shutdown queue drain finished: drained_events=%d "
            "pending_events=%d timed_out=%s elapsed_seconds=%.2f",
            drained,
            pending,
            timed_out,
            elapsed,
        )

    def _log_health(self, stream: BitbankPublicStream) -> None:
        now_ms = int(time.time() * 1000)
        processor_metrics = getattr(self.processor, "metrics", {})
        drain_window = getattr(self.processor, "drain_stream_timing_window", None)
        window_metrics = drain_window() if callable(drain_window) else {}

        def timing(prefix: str, phase: str) -> tuple[int, int]:
            key = f"{prefix}_{phase}"
            count = max(1, int(processor_metrics.get(f"{key}_count", 0)))
            total = int(processor_metrics.get(f"{key}_total_ms", 0))
            maximum = int(processor_metrics.get(f"{key}_max_ms", 0))
            return total // count, maximum

        def window_timing(prefix: str, phase: str) -> tuple[int, int, int]:
            key = f"{prefix}_{phase}"
            count = int(window_metrics.get(f"{key}_count", 0))
            if count <= 0:
                return 0, 0, 0
            total = int(window_metrics.get(f"{key}_total_ms", 0))
            maximum = int(window_metrics.get(f"{key}_max_ms", 0))
            return count, total // count, maximum

        ticker_lock_avg, ticker_lock_max = timing("stream_ticker", "lock_wait")
        ticker_write_avg, ticker_write_max = timing("stream_ticker", "repository_write")
        transaction_lock_avg, transaction_lock_max = timing("stream_transaction", "lock_wait")
        transaction_write_avg, transaction_write_max = timing("stream_transaction", "repository_write")
        ticker_lock_window = window_timing("stream_ticker", "lock_wait")
        ticker_write_window = window_timing("stream_ticker", "repository_write")
        transaction_lock_window = window_timing("stream_transaction", "lock_wait")
        transaction_write_window = window_timing("stream_transaction", "repository_write")
        channels: dict[str, dict[str, int]] = {}
        for channel in ("ticker", "transactions"):
            keys = [key for key in self.events_received if key.startswith(f"{channel}:")]
            last_received = [
                self.last_event_received_at_ms[key]
                for key in keys
                if key in self.last_event_received_at_ms
            ]
            last_event = [
                self.last_event_timestamp_ms[key]
                for key in keys
                if key in self.last_event_timestamp_ms
            ]
            channels[channel] = {
                "pairs_seen": len(keys),
                "events": sum(self.events_received[key] for key in keys),
                "max_receive_age_seconds": (
                    max(0, now_ms - min(last_received)) // 1000 if last_received else -1
                ),
                "max_exchange_event_age_seconds": (
                    max(0, now_ms - min(last_event)) // 1000 if last_event else -1
                ),
            }
        logger.info(
            "Bitbank public stream health: connected=%s reconnects=%d "
            "queue_size=%d ticker_queue_size=%d transaction_queue_size=%d "
            "dropped_messages=%d coalesced_ticker_messages=%d "
            "dropped_ticker_messages=%d dropped_transaction_messages=%d "
            "ticker_pairs=%d ticker_events=%d "
            "ticker_max_receive_age_seconds=%d ticker_max_exchange_event_age_seconds=%d "
            "transaction_pairs=%d transaction_events=%d "
            "transaction_max_receive_age_seconds=%d transaction_max_exchange_event_age_seconds=%d "
            "processed_ticker_events=%d processed_transaction_events=%d "
            "ticker_ingest_ms_avg=%d ticker_ingest_ms_max=%d "
            "ticker_lock_wait_ms_avg=%d ticker_lock_wait_ms_max=%d "
            "ticker_repository_write_ms_avg=%d ticker_repository_write_ms_max=%d "
            "ticker_lock_wait_window_samples=%d ticker_lock_wait_window_ms_avg=%d ticker_lock_wait_window_ms_max=%d "
            "ticker_repository_write_window_samples=%d ticker_repository_write_window_ms_avg=%d ticker_repository_write_window_ms_max=%d "
            "transaction_ingest_ms_avg=%d transaction_ingest_ms_max=%d "
            "transaction_lock_wait_ms_avg=%d transaction_lock_wait_ms_max=%d "
            "transaction_repository_write_ms_avg=%d transaction_repository_write_ms_max=%d "
            "transaction_lock_wait_window_samples=%d transaction_lock_wait_window_ms_avg=%d transaction_lock_wait_window_ms_max=%d "
            "transaction_repository_write_window_samples=%d transaction_repository_write_window_ms_avg=%d transaction_repository_write_window_ms_max=%d "
            "ingest_failures=%d",
            self.connected,
            self.reconnect_count,
            getattr(stream, "queue_size", -1),
            getattr(stream, "ticker_queue_size", -1),
            getattr(stream, "transaction_queue_size", -1),
            getattr(stream, "dropped_messages", 0),
            getattr(stream, "coalesced_ticker_messages", 0),
            getattr(stream, "dropped_ticker_messages", 0),
            getattr(stream, "dropped_transaction_messages", 0),
            channels["ticker"]["pairs_seen"],
            channels["ticker"]["events"],
            channels["ticker"]["max_receive_age_seconds"],
            channels["ticker"]["max_exchange_event_age_seconds"],
            channels["transactions"]["pairs_seen"],
            channels["transactions"]["events"],
            channels["transactions"]["max_receive_age_seconds"],
            channels["transactions"]["max_exchange_event_age_seconds"],
            self.events_processed["ticker"],
            self.events_processed["transactions"],
            self.processing_duration_ms_total["ticker"] // max(1, self.events_processed["ticker"]),
            self.processing_duration_ms_max["ticker"],
            ticker_lock_avg,
            ticker_lock_max,
            ticker_write_avg,
            ticker_write_max,
            *ticker_lock_window,
            *ticker_write_window,
            self.processing_duration_ms_total["transactions"] // max(1, self.events_processed["transactions"]),
            self.processing_duration_ms_max["transactions"],
            transaction_lock_avg,
            transaction_lock_max,
            transaction_write_avg,
            transaction_write_max,
            *transaction_lock_window,
            *transaction_write_window,
            sum(self.ingest_failures.values()),
        )

        queue_depths = {
            "ticker": int(getattr(stream, "ticker_queue_size", -1)),
            "transactions": int(getattr(stream, "transaction_queue_size", -1)),
        }
        previous_queues = getattr(self, "_last_health_queue_depths", None) or queue_depths
        last_received = getattr(self, "_last_health_received", Counter())
        last_processed = getattr(self, "_last_health_processed", Counter())
        throughput_fields: list[str] = []
        for channel in ("ticker", "transactions"):
            arrived = sum(
                count for key, count in self.events_received.items()
                if key.startswith(f"{channel}:")
            )
            processed = self.events_processed[channel]
            arrival_delta = arrived - last_received[channel]
            processed_delta = processed - last_processed[channel]
            throughput_fields.extend((
                f"{channel}_arrived_window={arrival_delta}",
                f"{channel}_processed_window={processed_delta}",
                f"{channel}_queue_start={previous_queues[channel]}",
                f"{channel}_queue_end={queue_depths[channel]}",
            ))
            last_received[channel] = arrived
            last_processed[channel] = processed
        self._last_health_received = last_received
        self._last_health_processed = last_processed
        self._last_health_queue_depths = queue_depths
        logger.info("Bitbank stream throughput window: %s", " ".join(throughput_fields))

        repository_phases = (
            "repository_deduplication",
            "repository_connection_acquire",
            "repository_transaction_begin",
            "repository_serialize",
            "repository_statement_prepare",
            "repository_sql_execute",
            "repository_result_materialize",
            "repository_transaction_complete",
            "repository_connection_release",
        )
        repository_fields: list[str] = []
        for phase in repository_phases:
            samples = int(window_metrics.get(f"{phase}_count", 0))
            total_ms = int(window_metrics.get(f"{phase}_total_ms", 0))
            max_ms = int(window_metrics.get(f"{phase}_max_ms", 0))
            average_ms = total_ms // samples if samples else 0
            repository_fields.extend((
                f"{phase}_samples={samples}",
                f"{phase}_ms_avg={average_ms}",
                f"{phase}_ms_max={max_ms}",
            ))
        logger.info("Bitbank repository write window: %s", " ".join(repository_fields))

        pool_event_names = (
            "connect",
            "checkout",
            "checkin",
            "invalidate",
            "soft_invalidate",
            "close",
            "reset",
        )
        pool_fields: list[str] = []
        for phase in pool_event_names:
            samples = int(window_metrics.get(f"pool_{phase}_count", 0))
            pool_fields.append(f"pool_{phase}_samples={samples}")
        age_samples = int(window_metrics.get("pool_connection_age_count", 0))
        age_total_ms = int(window_metrics.get("pool_connection_age_total_ms", 0))
        age_max_ms = int(window_metrics.get("pool_connection_age_max_ms", 0))
        age_average_ms = age_total_ms // age_samples if age_samples else 0
        pool_fields.extend((
            f"pool_connection_age_samples={age_samples}",
            f"pool_connection_age_ms_avg={age_average_ms}",
            f"pool_connection_age_ms_max={age_max_ms}",
        ))
        logger.info("Bitbank database pool window: %s", " ".join(pool_fields))

        read_methods = (
            "count_candle_events_by_utc_day",
            "count_candle_events_for_range",
            "get_candle_readiness_summary",
            "list_events",
            "list_candle_events",
            "get_persisted_candle_timestamps",
        )
        read_fields: list[str] = []
        for method in read_methods:
            prefix = f"repository_read_{method}"
            samples = int(window_metrics.get(f"{prefix}_count", 0))
            total_ms = int(window_metrics.get(f"{prefix}_total_ms", 0))
            max_ms = int(window_metrics.get(f"{prefix}_max_ms", 0))
            average_ms = total_ms // samples if samples else 0
            rows = int(window_metrics.get(f"{prefix}_rows_total", 0))
            errors = int(window_metrics.get(f"{prefix}_errors", 0))
            timeouts = int(window_metrics.get(f"{prefix}_timeouts", 0))
            read_fields.extend((
                f"{method}_samples={samples}",
                f"{method}_ms_avg={average_ms}",
                f"{method}_ms_max={max_ms}",
                f"{method}_rows={rows}",
                f"{method}_errors={errors}",
                f"{method}_timeouts={timeouts}",
            ))
            for phase in (
                "connection_acquire",
                "statement_timeout_setup",
                "statement_execute",
                "result_materialize",
                "connection_release",
            ):
                phase_samples = int(
                    window_metrics.get(f"{prefix}_{phase}_count", 0)
                )
                phase_total_ms = int(
                    window_metrics.get(f"{prefix}_{phase}_total_ms", 0)
                )
                phase_max_ms = int(
                    window_metrics.get(f"{prefix}_{phase}_max_ms", 0)
                )
                phase_average_ms = (
                    phase_total_ms // phase_samples if phase_samples else 0
                )
                read_fields.extend((
                    f"{method}_{phase}_samples={phase_samples}",
                    f"{method}_{phase}_ms_avg={phase_average_ms}",
                    f"{method}_{phase}_ms_max={phase_max_ms}",
                ))
        logger.info("Bitbank database read window: %s", " ".join(read_fields))

        drain_queue_metrics = getattr(stream, "drain_queue_metrics_window", None)
        queue_metrics = (
            drain_queue_metrics() if callable(drain_queue_metrics) else {}
        )
        queue_fields: list[str] = []
        for channel in ("ticker", "transactions"):
            for metric in (
                "raw_received",
                "queue_added",
                "dequeued",
                "coalesced",
                "dropped",
                "queue_high_water",
                "oldest_pending_age_ms",
            ):
                queue_fields.append(
                    f"{channel}_{metric}={int(queue_metrics.get(f'{channel}_{metric}', 0))}"
                )
        logger.info("Bitbank stream queue window: %s", " ".join(queue_fields))

        service_metrics = dict(self._service_window)
        self._service_window.clear()
        service_fields: list[str] = []
        for channel in ("ticker", "transactions"):
            queue_samples = int(service_metrics.get(f"{channel}_queue_wait_count", 0))
            queue_total_ms = int(service_metrics.get(f"{channel}_queue_wait_total_ms", 0))
            queue_max_ms = int(service_metrics.get(f"{channel}_queue_wait_max_ms", 0))
            queue_avg_ms = queue_total_ms // queue_samples if queue_samples else 0
            process_samples = int(service_metrics.get(f"{channel}_processing_count", 0))
            process_total_ms = int(service_metrics.get(f"{channel}_processing_total_ms", 0))
            process_max_ms = int(service_metrics.get(f"{channel}_processing_max_ms", 0))
            process_avg_ms = process_total_ms // process_samples if process_samples else 0
            service_fields.extend((
                f"{channel}_queue_wait_samples={queue_samples}",
                f"{channel}_queue_wait_ms_avg={queue_avg_ms}",
                f"{channel}_queue_wait_ms_max={queue_max_ms}",
                f"{channel}_processing_samples={process_samples}",
                f"{channel}_processing_ms_avg={process_avg_ms}",
                f"{channel}_processing_ms_max={process_max_ms}",
            ))
        transaction_envelopes = int(service_metrics.get("transactions_envelopes", 0))
        transaction_records = int(service_metrics.get("transactions_trade_records_total", 0))
        transaction_records_max = int(
            service_metrics.get("transactions_trade_records_max_per_envelope", 0)
        )
        records_per_envelope_avg = (
            transaction_records / transaction_envelopes
            if transaction_envelopes else 0.0
        )
        service_fields.extend((
            f"transactions_envelopes={transaction_envelopes}",
            f"transactions_trade_records_total={transaction_records}",
            f"transactions_trade_records_per_envelope_avg={records_per_envelope_avg:.2f}",
            f"transactions_trade_records_per_envelope_max={transaction_records_max}",
        ))
        for channel in ("ticker", "transactions"):
            for outcome in (
                "accepted",
                "duplicates",
                "stale",
                "future_timestamp",
                "out_of_order",
            ):
                service_fields.append(
                    f"{channel}_ingest_{outcome}="
                    f"{int(service_metrics.get(f'{channel}_ingest_{outcome}', 0))}"
                )
            service_fields.extend((
                f"{channel}_empty_envelopes="
                f"{int(service_metrics.get(f'{channel}_empty_envelopes', 0))}",
                f"{channel}_invalid_envelopes="
                f"{int(service_metrics.get(f'{channel}_invalid_envelopes', 0))}",
                f"{channel}_ingest_failures="
                f"{int(service_metrics.get(f'{channel}_ingest_failures', 0))}",
            ))
        for channel in ("ticker", "transactions"):
            batch_count = int(service_metrics.get(f"{channel}_batch_count", 0))
            batch_envelopes = int(
                service_metrics.get(f"{channel}_batch_envelopes_total", 0)
            )
            batch_total_ms = int(
                service_metrics.get(f"{channel}_batch_duration_total_ms", 0)
            )
            batch_max_ms = int(
                service_metrics.get(f"{channel}_batch_duration_max_ms", 0)
            )
            batch_avg_ms = batch_total_ms // batch_count if batch_count else 0
            service_fields.extend((
                f"{channel}_batch_count={batch_count}",
                f"{channel}_batch_envelopes={batch_envelopes}",
                f"{channel}_batch_duration_ms_avg={batch_avg_ms}",
                f"{channel}_batch_duration_ms_max={batch_max_ms}",
            ))
        logger.info("Bitbank stream service window: %s", " ".join(service_fields))

    async def run(self, pairs: list[str]) -> None:
        valid_pairs = sorted({pair.strip().lower() for pair in pairs if pair.strip()})
        if not valid_pairs:
            raise ValueError("At least one market pair is required for stream ingestion.")

        logger.info(
            "Bitbank public stream worker starting: pairs=%d health_interval_seconds=%.1f",
            len(valid_pairs), self.health_log_interval_seconds,
        )
        while True:
            stream = self.stream_factory(self.settings.bitbank_stream_url)
            try:
                logger.info(
                    "Bitbank public stream connection attempt: pairs=%d url=%s",
                    len(valid_pairs), self.settings.bitbank_stream_url,
                )
                for pair in valid_pairs:
                    await stream.subscribe_ticker(pair)
                    await stream.subscribe_transactions(pair)
                logger.info("Bitbank public stream subscriptions prepared: pairs=%d", len(valid_pairs))
                await asyncio.wait_for(stream.connect(), timeout=15.0)
                self.connected = stream.connected
                logger.info("Bitbank public stream connected for %d pairs", len(valid_pairs))
                last_health_log = time.monotonic()

                while True:
                    try:
                        get_event_batch = getattr(stream, "get_event_batch", None)
                        if callable(get_event_batch):
                            events = await asyncio.wait_for(
                                get_event_batch(),
                                timeout=self.health_log_interval_seconds,
                            )
                        else:
                            events = [await asyncio.wait_for(
                                stream.get_event(),
                                timeout=self.health_log_interval_seconds,
                            )]
                    except TimeoutError:
                        self._log_health(stream)
                        last_health_log = time.monotonic()
                        continue

                    await self._process_event_batch_safely(events)
                    if time.monotonic() - last_health_log >= self.health_log_interval_seconds:
                        self._log_health(stream)
                        last_health_log = time.monotonic()
            except asyncio.CancelledError:
                await self._drain_pending_events(stream)
                raise
            except Exception:
                self.reconnect_count += 1
                logger.exception("Bitbank public stream stopped; reconnecting")
            finally:
                self.connected = False
                try:
                    await stream.disconnect()
                except Exception:
                    logger.exception("Error while closing Bitbank stream")
            await asyncio.sleep(self.reconnect_delay_seconds)
