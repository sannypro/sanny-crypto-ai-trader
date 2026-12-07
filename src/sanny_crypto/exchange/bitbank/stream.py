"""Bitbank Socket.IO public stream client.

Bitbank's public stream uses Socket.IO 4.x over Engine.IO v4, not a raw WebSocket
message protocol. This adapter subscribes to ticker and transaction rooms only.
Depth-diff is intentionally deferred until the sequence-aware local order book is built.
"""

import asyncio
import time
from collections import Counter, deque
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

import socketio

from sanny_crypto.exchange.bitbank.client import normalize_pair


StreamChannel = Literal["ticker", "transactions"]


@dataclass(frozen=True, slots=True)
class PublicStreamEvent:
    room_name: str
    channel: str
    pair: str
    data: dict[str, Any]
    received_at_ms: int


class BitbankPublicStream:
    """Bounded Socket.IO subscriber with latest-value ticker coalescing.

    Ticker snapshots are state updates, so only the newest pending snapshot per
    pair is useful to the consumer. Transaction messages are kept in a separate
    bounded FIFO and are preferred over ticker snapshots to protect trade data.
    """

    TRANSACTION_BURST_LIMIT = 4

    def __init__(
        self,
        base_url: str = "https://stream.bitbank.cc",
        *,
        socket_client: Any | None = None,
        queue_maxsize: int = 1000,
    ) -> None:
        if queue_maxsize < 1:
            raise ValueError("queue_maxsize must be at least 1.")
        self.base_url = base_url.rstrip("/")
        self._sio = socket_client or socketio.AsyncClient(
            reconnection=True,
            reconnection_attempts=0,
            reconnection_delay=1,
            reconnection_delay_max=30,
            randomization_factor=0.2,
        )
        self._transaction_queue: asyncio.Queue[PublicStreamEvent] = asyncio.Queue(
            maxsize=queue_maxsize
        )
        self._transaction_received_at_ms: deque[int] = deque()
        self._ticker_pending: dict[str, PublicStreamEvent] = {}
        self._ticker_order: deque[str] = deque()
        self._queue_metrics_window: Counter[str] = Counter()
        self._queue_maxsize = queue_maxsize
        self._event_ready = asyncio.Event()
        self._transaction_burst = 0
        self._rooms: set[str] = set()
        # Keep the legacy aggregate counter while exposing the reason for drops.
        self.dropped_messages = 0
        self.coalesced_ticker_messages = 0
        self.dropped_ticker_messages = 0
        self.dropped_transaction_messages = 0
        self._sio.on("message", self._handle_message)
        self._sio.on("connect", self._handle_connect)

    @property
    def connected(self) -> bool:
        return bool(self._sio.connected)

    @property
    def queue_size(self) -> int:
        """Total buffered transaction events and distinct pending ticker pairs."""
        return self._transaction_queue.qsize() + len(self._ticker_pending)

    @property
    def ticker_queue_size(self) -> int:
        """Number of distinct ticker snapshots waiting for processing."""
        return len(self._ticker_pending)

    @property
    def transaction_queue_size(self) -> int:
        """Number of FIFO transaction events waiting for processing."""
        return self._transaction_queue.qsize()

    @property
    def oldest_transaction_pending_age_ms(self) -> int:
        """Age of the oldest queued transaction, or zero when the queue is empty."""
        if not self._transaction_received_at_ms:
            return 0
        return max(0, int(time.time() * 1000) - self._transaction_received_at_ms[0])

    @property
    def oldest_ticker_pending_age_ms(self) -> int:
        """Age of the oldest pending ticker snapshot, or zero when empty."""
        if not self._ticker_order:
            return 0
        oldest = self._ticker_pending.get(self._ticker_order[0])
        if oldest is None:
            return 0
        return max(0, int(time.time() * 1000) - oldest.received_at_ms)

    def _record_queue_depth_high_water(self, channel: str) -> None:
        depth = (
            self.ticker_queue_size
            if channel == "ticker"
            else self.transaction_queue_size
        )
        key = f"{channel}_queue_high_water"
        self._queue_metrics_window[key] = max(
            self._queue_metrics_window[key], depth
        )

    def drain_queue_metrics_window(self) -> dict[str, int]:
        """Return and reset bounded producer/consumer counters for one health window."""
        self._record_queue_depth_high_water("ticker")
        self._record_queue_depth_high_water("transactions")
        snapshot = dict(self._queue_metrics_window)
        snapshot["ticker_oldest_pending_age_ms"] = self.oldest_ticker_pending_age_ms
        snapshot["transactions_oldest_pending_age_ms"] = (
            self.oldest_transaction_pending_age_ms
        )
        self._queue_metrics_window.clear()
        self._queue_metrics_window["ticker_queue_high_water"] = self.ticker_queue_size
        self._queue_metrics_window["transactions_queue_high_water"] = (
            self.transaction_queue_size
        )
        return snapshot

    async def connect(self) -> None:
        if self.connected:
            return
        await self._sio.connect(
            self.base_url,
            transports=["websocket"],
            socketio_path="socket.io",
            wait_timeout=10,
        )

    async def subscribe(self, pair: str, channel: StreamChannel = "ticker") -> None:
        normalized_pair = normalize_pair(pair)
        if channel not in {"ticker", "transactions"}:
            raise ValueError("Supported Bitbank public stream channels: ticker, transactions.")
        room = f"{channel}_{normalized_pair}"
        self._rooms.add(room)
        if self.connected:
            await self._sio.emit("join-room", room)

    async def subscribe_ticker(self, pair: str) -> None:
        await self.subscribe(pair, "ticker")

    async def subscribe_transactions(self, pair: str) -> None:
        await self.subscribe(pair, "transactions")

    async def _handle_connect(self) -> None:
        for room in sorted(self._rooms):
            await self._sio.emit("join-room", room)

    def _count_drop(self, channel: str) -> None:
        self.dropped_messages += 1
        self._queue_metrics_window[f"{channel}_dropped"] += 1
        if channel == "ticker":
            self.dropped_ticker_messages += 1
        else:
            self.dropped_transaction_messages += 1

    async def _handle_message(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        room_name = payload.get("room_name")
        envelope = payload.get("message", {})
        if not isinstance(room_name, str) or not isinstance(envelope, dict):
            return

        channel, separator, pair = room_name.partition("_")
        if not separator or channel not in {"ticker", "transactions"} or not pair:
            return
        data = envelope.get("data", {})
        if not isinstance(data, dict):
            return

        event = PublicStreamEvent(
            room_name=room_name,
            channel=channel,
            pair=pair,
            data=data,
            received_at_ms=int(time.time() * 1000),
        )
        self._queue_metrics_window[f"{channel}_raw_received"] += 1
        if channel == "ticker":
            # A ticker is a replaceable snapshot. Keep one pending value per pair
            # instead of letting high-frequency snapshots evict transaction data.
            if pair in self._ticker_pending:
                self.coalesced_ticker_messages += 1
                self.dropped_messages += 1
                self._queue_metrics_window["ticker_coalesced"] += 1
            else:
                if len(self._ticker_pending) >= self._queue_maxsize:
                    oldest_pair = self._ticker_order.popleft()
                    self._ticker_pending.pop(oldest_pair, None)
                    self._count_drop("ticker")
                self._ticker_order.append(pair)
                self._queue_metrics_window["ticker_queue_added"] += 1
            self._ticker_pending[pair] = event
            self._record_queue_depth_high_water("ticker")
        else:
            # Preserve FIFO ordering for transactions. If this independent bounded
            # queue ever saturates, make the loss explicit instead of silently
            # allowing ticker snapshots to evict trades.
            if self._transaction_queue.full():
                try:
                    self._transaction_queue.get_nowait()
                    self._transaction_queue.task_done()
                    if self._transaction_received_at_ms:
                        self._transaction_received_at_ms.popleft()
                    self._count_drop("transactions")
                except asyncio.QueueEmpty:
                    pass
            self._transaction_queue.put_nowait(event)
            self._transaction_received_at_ms.append(event.received_at_ms)
            self._queue_metrics_window["transactions_queue_added"] += 1
            self._record_queue_depth_high_water("transactions")
        self._event_ready.set()

    def _has_pending_events(self) -> bool:
        return bool(self._ticker_pending) or not self._transaction_queue.empty()

    async def get_event(self) -> PublicStreamEvent:
        while True:
            has_transactions = not self._transaction_queue.empty()
            has_tickers = bool(self._ticker_pending)

            if has_transactions and (
                self._transaction_burst < self.TRANSACTION_BURST_LIMIT or not has_tickers
            ):
                self._transaction_burst += 1
                event = self._transaction_queue.get_nowait()
                self._transaction_queue.task_done()
                if self._transaction_received_at_ms:
                    self._transaction_received_at_ms.popleft()
                self._queue_metrics_window["transactions_dequeued"] += 1
            elif has_tickers:
                pair = self._ticker_order.popleft()
                event = self._ticker_pending.pop(pair)
                self._queue_metrics_window["ticker_dequeued"] += 1
                self._transaction_burst = 0
            elif has_transactions:
                self._transaction_burst = 1
                event = self._transaction_queue.get_nowait()
                self._transaction_queue.task_done()
                if self._transaction_received_at_ms:
                    self._transaction_received_at_ms.popleft()
                self._queue_metrics_window["transactions_dequeued"] += 1
            else:
                self._event_ready.clear()
                # Recheck after clearing to avoid losing a wake-up between the
                # initial empty check and Event.clear().
                if self._has_pending_events():
                    continue
                await self._event_ready.wait()
                continue

            if not self._has_pending_events():
                self._event_ready.clear()
            return event

    async def get_event_batch(
        self, *, max_transaction_events: int | None = None
    ) -> list[PublicStreamEvent]:
        """Return one fair event batch, draining only contiguous FIFO transactions.

        The batch never exceeds the transaction burst budget. If a ticker is
        waiting, the next call after the burst still serves that ticker before
        more transactions.
        """
        batch_limit = (
            self.TRANSACTION_BURST_LIMIT
            if max_transaction_events is None
            else max_transaction_events
        )
        if batch_limit < 1:
            raise ValueError("max_transaction_events must be at least 1.")
        batch_limit = min(batch_limit, self.TRANSACTION_BURST_LIMIT)

        first = await self.get_event()
        events = [first]
        if first.channel != "transactions":
            return events

        while len(events) < batch_limit and not self._transaction_queue.empty():
            has_tickers = bool(self._ticker_pending)
            if has_tickers and self._transaction_burst >= self.TRANSACTION_BURST_LIMIT:
                break
            event = self._transaction_queue.get_nowait()
            self._transaction_queue.task_done()
            if self._transaction_received_at_ms:
                self._transaction_received_at_ms.popleft()
            self._queue_metrics_window["transactions_dequeued"] += 1
            self._transaction_burst += 1
            events.append(event)

        if not self._has_pending_events():
            self._event_ready.clear()
        return events

    async def iter_events(self) -> AsyncIterator[PublicStreamEvent]:
        while True:
            yield await self.get_event()

    async def disconnect(self) -> None:
        if self.connected:
            await self._sio.disconnect()
