"""Bitbank Socket.IO public stream client.

Bitbank's public stream uses Socket.IO 4.x over Engine.IO v4, not a raw WebSocket
message protocol. This adapter subscribes to ticker and transaction rooms only.
Depth-diff is intentionally deferred until the sequence-aware local order book is built.
"""

import asyncio
import time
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
    """Bounded-queue Socket.IO subscriber for Bitbank public market events."""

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
        self._queue: asyncio.Queue[PublicStreamEvent] = asyncio.Queue(maxsize=queue_maxsize)
        self._rooms: set[str] = set()
        self.dropped_messages = 0
        self._sio.on("message", self._handle_message)
        self._sio.on("connect", self._handle_connect)

    @property
    def connected(self) -> bool:
        return bool(self._sio.connected)

    @property
    def queue_size(self) -> int:
        """Current buffered event count, exposed for bounded-queue diagnostics."""
        return self._queue.qsize()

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
        if self._queue.full():
            try:
                self._queue.get_nowait()
                self._queue.task_done()
                self.dropped_messages += 1
            except asyncio.QueueEmpty:
                pass
        self._queue.put_nowait(event)

    async def get_event(self) -> PublicStreamEvent:
        event = await self._queue.get()
        self._queue.task_done()
        return event

    async def iter_events(self) -> AsyncIterator[PublicStreamEvent]:
        while True:
            yield await self.get_event()

    async def disconnect(self) -> None:
        if self.connected:
            await self._sio.disconnect()
