"""Load historical closed candles from the normalized market event store."""
import asyncio
import logging
import time
from collections import OrderedDict
from typing import Protocol

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.backtest.engine import INTERVAL_MS, ShortTermBacktestEngine
from sanny_crypto.backtest.models import BacktestResponse
from sanny_crypto.market_data.models import NormalizedMarketEvent
from sanny_crypto.strategy.models import StrategyName


LOGGER = logging.getLogger("uvicorn.error")
CANDLE_HISTORY_QUERY_TIMEOUT_MS = 15_000
CANDLE_HISTORY_PAGE_SIZE = 1_000


class CandleEventRepository(Protocol):
    async def list_candle_events(
        self, *, pair: str, interval: str | None = None,
        limit: int = 12_000,
        statement_timeout_ms: int | None = None,
        start_timestamp_ms: int | None = None,
    ) -> list[NormalizedMarketEvent]: ...
    async def list_candle_events_page(
        self, *, pair: str, interval: str, limit: int,
        statement_timeout_ms: int | None = None,
        start_timestamp_ms: int | None = None,
        end_timestamp_ms: int | None = None,
    ) -> list[NormalizedMarketEvent]: ...
    async def list_events(
        self, *, limit: int = 100, pair: str | None = None,
        event_type: str | None = None,
    ) -> list[NormalizedMarketEvent]: ...


class BacktestService:
    def __init__(self, repository: CandleEventRepository, engine: ShortTermBacktestEngine) -> None:
        self.repository = repository
        self.engine = engine
        self._frame_cache: OrderedDict[tuple, tuple[float, dict[str, tuple[AnalysisCandle, ...]]]] = OrderedDict()
        self._frame_cache_guard = asyncio.Lock()
        self._frame_cache_locks: dict[tuple, asyncio.Lock] = {}
        self._frame_cache_hits = 0
        self._frame_cache_misses = 0
        self._frame_cache_coalesced_waiters = 0
        self._frame_cache_bypasses = 0

    def cache_metrics(self) -> dict[str, int | float]:
        """Return process-local counters for the short-lived candle history cache."""
        total = self._frame_cache_hits + self._frame_cache_misses
        return {
            "hits": self._frame_cache_hits,
            "misses": self._frame_cache_misses,
            "coalesced_waiters": self._frame_cache_coalesced_waiters,
            "bypasses": self._frame_cache_bypasses,
            "entries": len(self._frame_cache),
            "max_entries": 32,
            "ttl_seconds": 8,
            "hit_rate_pct": round(self._frame_cache_hits * 100 / total, 1) if total else 0.0,
        }

    async def get_readiness_summary(
        self,
        pair: str,
        *,
        now_ms: int,
        required_counts: dict[str, int],
    ) -> dict[str, dict[str, int | None]] | None:
        """Use a database-side summary when the repository supports it."""
        loader = getattr(self.repository, "get_candle_readiness_summary", None)
        if not callable(loader):
            return None
        return await loader(
            pair=pair,
            now_ms=now_ms,
            required_counts=required_counts,
        )

    @staticmethod
    def _closed_candle(event: NormalizedMarketEvent, *, now_ms: int) -> AnalysisCandle | None:
        payload = dict(event.payload)
        interval = payload.get("interval")
        duration = INTERVAL_MS.get(interval)
        if duration is None or payload.get("is_closed") is False:
            return None
        if payload.get("is_closed") is True:
            is_closed = True
        elif event.source == "rest_historical":
            timestamp = int(payload.get("timestamp", -1))
            is_closed = timestamp >= 0 and timestamp + duration <= now_ms
        else:
            is_closed = False
        if not is_closed:
            return None
        payload["is_closed"] = True
        try:
            return AnalysisCandle.model_validate(payload)
        except Exception:
            return None

    async def load_frames(
        self,
        pair: str,
        *,
        limit: int = 1000,
        now_ms: int | None = None,
        interval_limits: dict[str, int] | None = None,
        log_progress: bool = False,
        history_window_multiplier: int | None = None,
    ) -> dict[str, list[AnalysisCandle]]:
        """Load closed candles, reusing a very short-lived per-process read cache."""
        if not 60 <= limit <= 12000:
            raise ValueError(
                "Backtest lookback must be between 60 and 12000 candles per timeframe."
            )
        selected_limits = interval_limits or {}
        if history_window_multiplier is not None and not 1 <= history_window_multiplier <= 10:
            raise ValueError("History window multiplier must be between 1 and 10.")
        if any(
            interval not in {"1min", "5min", "15min"}
            or not 60 <= int(count) <= 12000
            for interval, count in selected_limits.items()
        ):
            raise ValueError("Per-interval lookback limits must be 60..12000 for supported timeframes.")

        # Explicit clocks are used by deterministic backtests/tests and deliberately
        # bypass the runtime cache. Runtime callers share data for at most 8 seconds,
        # and the minute bucket prevents a cached pre-close frame crossing a candle
        # boundary. This cache is process-local and never persists trading decisions.
        if now_ms is not None or log_progress:
            self._frame_cache_bypasses += 1
            return await self._load_frames_uncached(
                pair,
                limit=limit,
                now_ms=now_ms,
                interval_limits=selected_limits,
                log_progress=log_progress,
                history_window_multiplier=history_window_multiplier,
            )

        cache_identity = (
            pair.strip().lower(),
            limit,
            tuple(sorted((name, int(count)) for name, count in selected_limits.items())),
            history_window_multiplier,
        )
        async with self._frame_cache_guard:
            lock = self._frame_cache_locks.get(cache_identity)
            if lock is None:
                lock = asyncio.Lock()
                self._frame_cache_locks[cache_identity] = lock
            if len(self._frame_cache_locks) > 64:
                for old_key, old_lock in list(self._frame_cache_locks.items()):
                    if len(self._frame_cache_locks) <= 48:
                        break
                    if old_key != cache_identity and not old_lock.locked():
                        self._frame_cache_locks.pop(old_key, None)

        if lock.locked():
            self._frame_cache_coalesced_waiters += 1
        async with lock:
            # Recompute the minute bucket after acquiring the per-request lock.
            # A waiter may have crossed a candle boundary while another read was
            # in flight; it must not reuse the prior minute's cache entry.
            cache_key = (*cache_identity, int(time.time() * 1000) // 60_000)
            cached = self._frame_cache.get(cache_key)
            now_monotonic = time.monotonic()
            if cached is not None and cached[0] > now_monotonic:
                self._frame_cache_hits += 1
                self._frame_cache.move_to_end(cache_key)
                return {name: [row.model_copy(deep=True) for row in rows] for name, rows in cached[1].items()}
            if cached is not None:
                self._frame_cache.pop(cache_key, None)

            self._frame_cache_misses += 1
            frames = await self._load_frames_uncached(
                pair,
                limit=limit,
                now_ms=None,
                interval_limits=selected_limits,
                log_progress=log_progress,
                history_window_multiplier=history_window_multiplier,
            )
            self._frame_cache[cache_key] = (
                time.monotonic() + 8.0,
                {name: tuple(rows) for name, rows in frames.items()},
            )
            self._frame_cache.move_to_end(cache_key)
            while len(self._frame_cache) > 32:
                self._frame_cache.popitem(last=False)
            return {name: [row.model_copy(deep=True) for row in rows] for name, rows in frames.items()}

    async def _load_frames_uncached(
        self,
        pair: str,
        *,
        limit: int,
        now_ms: int | None,
        interval_limits: dict[str, int],
        log_progress: bool,
        history_window_multiplier: int | None,
    ) -> dict[str, list[AnalysisCandle]]:
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        normalized_pair = pair.strip().lower()

        if hasattr(self.repository, "list_candle_events"):
            # Keep timeframe reads sequential and split large lookbacks into pages.
            # A single 9,600-row 1m DISTINCT ON query can hold the only app DB client
            # for most of its 15-second timeout. Each page releases its connection
            # before the next one, allowing stream writes and health requests to run.
            events = []
            for interval in ("1min", "5min", "15min"):
                query_limit = int(interval_limits.get(interval, limit))
                history_start = (
                    now - INTERVAL_MS[interval] * query_limit * history_window_multiplier
                    if history_window_multiplier is not None else None
                )
                query_started = time.monotonic()
                rows_for_interval = 0
                if hasattr(self.repository, "list_candle_events_page"):
                    remaining = query_limit
                    end_timestamp_ms = None
                    page_number = 0
                    while remaining > 0:
                        page_limit = min(CANDLE_HISTORY_PAGE_SIZE, remaining)
                        page_started = time.monotonic()
                        page = await self.repository.list_candle_events_page(
                            pair=normalized_pair,
                            interval=interval,
                            limit=page_limit,
                            statement_timeout_ms=CANDLE_HISTORY_QUERY_TIMEOUT_MS,
                            start_timestamp_ms=history_start,
                            end_timestamp_ms=end_timestamp_ms,
                        )
                        page_number += 1
                        events.extend(page)
                        rows_for_interval += len(page)
                        remaining -= len(page)
                        if log_progress:
                            LOGGER.info(
                                "Backfill readiness history page loaded: pair=%s "
                                "interval=%s page=%d page_rows=%d total_rows=%d "
                                "limit=%d query_seconds=%.1f",
                                normalized_pair,
                                interval,
                                page_number,
                                len(page),
                                rows_for_interval,
                                query_limit,
                                time.monotonic() - page_started,
                            )
                        if len(page) < page_limit:
                            break
                        next_end_timestamp_ms = min(
                            event.event_timestamp_ms for event in page
                        )
                        if (
                            end_timestamp_ms is not None
                            and next_end_timestamp_ms >= end_timestamp_ms
                        ):
                            raise RuntimeError(
                                "Candle history pagination did not advance its timestamp cursor."
                            )
                        if (
                            history_start is not None
                            and next_end_timestamp_ms <= history_start
                        ):
                            break
                        end_timestamp_ms = next_end_timestamp_ms
                else:
                    rows = await self.repository.list_candle_events(
                        pair=normalized_pair,
                        interval=interval,
                        limit=query_limit,
                        statement_timeout_ms=CANDLE_HISTORY_QUERY_TIMEOUT_MS,
                        start_timestamp_ms=history_start,
                    )
                    events.extend(rows)
                    rows_for_interval = len(rows)
                if log_progress:
                    LOGGER.info(
                        "Backfill readiness history loaded: pair=%s interval=%s "
                        "rows=%d limit=%d pages=%d query_seconds=%.1f",
                        normalized_pair,
                        interval,
                        rows_for_interval,
                        query_limit,
                        page_number if hasattr(self.repository, "list_candle_events_page") else 1,
                        time.monotonic() - query_started,
                    )
        else:
            # Backward-compatible fallback for lightweight repositories and tests.
            events = await self.repository.list_events(
                limit=1000, pair=normalized_pair, event_type="candle"
            )

        revisions: dict[tuple[str, int], tuple[int, AnalysisCandle]] = {}
        for event in events:
            candle = self._closed_candle(event, now_ms=now)
            if candle is None or candle.pair != normalized_pair:
                continue
            key = (candle.interval, candle.timestamp)
            current = revisions.get(key)
            if current is None or event.received_at_ms > current[0]:
                revisions[key] = (event.received_at_ms, candle)

        frames: dict[str, list[AnalysisCandle]] = {}
        for interval in ("1min", "5min", "15min"):
            rows = [value[1] for key, value in revisions.items() if key[0] == interval]
            frame_limit = int(interval_limits.get(interval, limit))
            frames[interval] = sorted(rows, key=lambda item: item.timestamp)[-frame_limit:]
        return frames

    async def run(
        self, pair: str, strategy: StrategyName, *, limit: int = 2000,
        initial_capital_jpy, taker_fee_bps_per_side, slippage_bps_per_side,
        spread_cost_buffer_bps, quantity_step, max_holding_bars: int = 30,
        fee_source: str = "configured_assumption",
        trade_start_timestamp_ms: int | None = None,
        include_stress_scenarios: bool = True, now_ms: int | None = None,
    ) -> BacktestResponse:
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        normalized_pair = pair.strip().lower()
        frames = await self.load_frames(normalized_pair, limit=limit, now_ms=now)
        missing = [interval for interval in ("1min", "5min", "15min") if len(frames[interval]) < 60]
        if missing:
            raise LookupError("Insufficient historical closed-candle data for: " + ", ".join(missing))
        return self.engine.run(
            normalized_pair, strategy, frames,
            initial_capital_jpy=initial_capital_jpy,
            taker_fee_bps_per_side=taker_fee_bps_per_side,
            slippage_bps_per_side=slippage_bps_per_side,
            spread_cost_buffer_bps=spread_cost_buffer_bps,
            quantity_step=quantity_step,
            max_holding_bars=max_holding_bars,
            fee_source=fee_source,
            trade_start_timestamp_ms=trade_start_timestamp_ms,
            include_stress_scenarios=include_stress_scenarios,
            now_ms=now,
        )
