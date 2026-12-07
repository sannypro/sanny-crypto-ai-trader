"""Deduplication, freshness, monotonic timestamp, and sequence controls."""

from collections import deque
from dataclasses import dataclass
from typing import Literal

from sanny_crypto.market_data.models import NormalizedMarketEvent


QualityStatus = Literal[
    "accepted",
    "duplicate",
    "stale",
    "out_of_order",
    "future_timestamp",
]


@dataclass(frozen=True, slots=True)
class QualityDecision:
    status: QualityStatus
    reason: str


class DataQualityGate:
    """Small in-process guard. Persistent event IDs provide restart-safe deduplication."""

    def __init__(
        self,
        *,
        max_event_age_ms: dict[str, int | None] | None = None,
        future_tolerance_ms: int = 10_000,
        dedupe_capacity: int = 100_000,
    ) -> None:
        if future_tolerance_ms < 0 or dedupe_capacity < 1:
            raise ValueError("Quality-gate limits must be positive.")
        self.max_event_age_ms = max_event_age_ms or {
            "ticker": 120_000,
            "trade": 60_000,
            "order_book": 120_000,
            "candle": None,
        }
        self.future_tolerance_ms = future_tolerance_ms
        self._event_ids: set[str] = set()
        self._event_order: deque[str] = deque()
        self._last_timestamp: dict[tuple[str, str, str], int] = {}
        self._last_sequence: dict[tuple[str, str], int] = {}
        self.dedupe_capacity = dedupe_capacity

    def check(
        self,
        event: NormalizedMarketEvent,
        *,
        now_ms: int,
        commit: bool = True,
    ) -> QualityDecision:
        if event.event_id in self._event_ids:
            return QualityDecision("duplicate", "Event ID has already been observed.")

        if event.event_timestamp_ms > now_ms + self.future_tolerance_ms:
            return QualityDecision("future_timestamp", "Exchange timestamp is too far in the future.")

        if event.source != "rest_historical":
            age_limit = self.max_event_age_ms.get(event.event_type)
            age_ms = max(0, now_ms - event.event_timestamp_ms)
            if age_limit is not None and age_ms > age_limit:
                return QualityDecision("stale", f"Event is older than the {age_limit} ms freshness limit.")

            key = (event.exchange, event.pair, event.event_type)
            last_timestamp = self._last_timestamp.get(key)
            if last_timestamp is not None and event.event_timestamp_ms < last_timestamp:
                return QualityDecision("out_of_order", "Event timestamp moved backwards.")

            if event.event_type == "order_book" and event.sequence_id is not None:
                sequence_key = (event.exchange, event.pair)
                try:
                    current_sequence = int(event.sequence_id)
                except ValueError:
                    return QualityDecision("out_of_order", "Order-book sequence ID is not numeric.")
                last_sequence = self._last_sequence.get(sequence_key)
                if last_sequence is not None and current_sequence <= last_sequence:
                    return QualityDecision("out_of_order", "Order-book sequence ID did not advance.")

        if commit:
            self.commit(event)
        return QualityDecision("accepted", "Event passed data-quality checks.")

    def last_timestamp_for(self, event: NormalizedMarketEvent) -> int | None:
        """Return the committed timestamp for an event's monotonicity key."""
        key = (event.exchange, event.pair, event.event_type)
        return self._last_timestamp.get(key)

    def commit(self, event: NormalizedMarketEvent) -> None:
        """Remember an event only after its persistence operation succeeds."""
        self._remember(event.event_id)
        if event.source == "rest_historical":
            return

        key = (event.exchange, event.pair, event.event_type)
        last_timestamp = self._last_timestamp.get(key)
        self._last_timestamp[key] = max(
            event.event_timestamp_ms, last_timestamp or 0
        )
        if event.event_type == "order_book" and event.sequence_id is not None:
            sequence_key = (event.exchange, event.pair)
            self._last_sequence[sequence_key] = int(event.sequence_id)

    def _remember(self, event_id: str) -> None:
        self._event_ids.add(event_id)
        self._event_order.append(event_id)
        while len(self._event_order) > self.dedupe_capacity:
            expired = self._event_order.popleft()
            self._event_ids.discard(expired)
