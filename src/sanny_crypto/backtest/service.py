"""Load historical closed candles from the normalized market event store."""
import logging
import time
from typing import Protocol

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.backtest.engine import INTERVAL_MS, ShortTermBacktestEngine
from sanny_crypto.backtest.models import BacktestResponse
from sanny_crypto.market_data.models import NormalizedMarketEvent
from sanny_crypto.strategy.models import StrategyName


LOGGER = logging.getLogger("uvicorn.error")
CANDLE_HISTORY_QUERY_TIMEOUT_MS = 15_000


class CandleEventRepository(Protocol):
    async def list_candle_events(
        self, *, pair: str, interval: str | None = None,
        limit: int = 12_000,
        statement_timeout_ms: int | None = None,
        start_timestamp_ms: int | None = None,
    ) -> list[NormalizedMarketEvent]: ...
    async def list_events(
        self, *, limit: int = 100, pair: str | None = None,
        event_type: str | None = None,
    ) -> list[NormalizedMarketEvent]: ...


class BacktestService:
    def __init__(self, repository: CandleEventRepository, engine: ShortTermBacktestEngine) -> None:
        self.repository = repository
        self.engine = engine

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
        """Load deduplicated closed candles; limit applies separately to each timeframe."""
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
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        normalized_pair = pair.strip().lower()

        if hasattr(self.repository, "list_candle_events"):
            # Query timeframes sequentially: the app shares a small Supavisor pool,
            # and concurrent 1m/5m/15m reads can monopolize every connection.
            # list_candle_events applies its SQL revision-deduplication before LIMIT,
            # so fetching 3x the requested bars only wastes DB/network/Python memory.
            events = []
            for interval in ("1min", "5min", "15min"):
                query_limit = int(selected_limits.get(interval, limit))
                query_started = time.monotonic()
                rows = await self.repository.list_candle_events(
                    pair=normalized_pair,
                    interval=interval,
                    limit=query_limit,
                    statement_timeout_ms=CANDLE_HISTORY_QUERY_TIMEOUT_MS,
                    start_timestamp_ms=(
                        now - INTERVAL_MS[interval] * query_limit * history_window_multiplier
                        if history_window_multiplier is not None else None
                    ),
                )
                if log_progress:
                    LOGGER.info(
                        "Backfill readiness history loaded: pair=%s interval=%s "
                        "rows=%d limit=%d query_seconds=%.1f",
                        normalized_pair,
                        interval,
                        len(rows),
                        query_limit,
                        time.monotonic() - query_started,
                    )
                events.extend(rows)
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
            frame_limit = int(selected_limits.get(interval, limit))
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
