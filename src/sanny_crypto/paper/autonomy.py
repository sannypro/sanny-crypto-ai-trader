"""Gemini-first market analysis followed by independent Python validation and paper entry."""

import asyncio
import logging
from collections import Counter
from decimal import Decimal, InvalidOperation

from sqlalchemy.exc import OperationalError

from sanny_crypto.news.service import NewsRefreshCooldownError
from sanny_crypto.paper.models import PaperAutoEntryCycleResponse, PaperEntryRequest

LOGGER = logging.getLogger(__name__)
MAX_LATEST_1M_CANDLE_AGE_MS = 300_000
# Gemini receives the latest 60 bars; Python strategy research uses 250.
# Load that shared 250-bar closed-candle window once, then reuse it for both
# independent analyses instead of issuing a second three-timeframe DB read.
SNAPSHOT_CANDLE_LIMIT = 250
SNAPSHOT_DB_RETRY_ATTEMPTS = 3
SNAPSHOT_DB_RETRY_DELAYS_SECONDS = (1.0, 2.0)


class PaperAutoEntryService:
    """Require Gemini context, Python strategy confirmation and walk-forward qualification."""

    def __init__(
        self,
        *,
        catalog_client,
        market_client,
        scanner_engine,
        selection_service,
        paper_execution_service,
        gemini_interpreter,
        backtest_service,
        strategy_research_service,
        news_intelligence_service=None,
        max_pairs: int = 3,
        candle_limit: int = 12000,
        entry_interval_seconds: int = 3600,
        enabled: bool = True,
        audit_repository=None,
        shadow_fee_bps_per_side: Decimal = Decimal('12'),
        shadow_slippage_bps_per_side: Decimal = Decimal('5'),
        shadow_spread_cost_bps: Decimal = Decimal('10'),
    ) -> None:
        if not 1 <= max_pairs <= 200:
            raise ValueError("Autonomous selector research capacity must be between one and 200 pairs.")
        if not 9600 <= candle_limit <= 12000:
            raise ValueError("Autonomous selector candle limit must be between 9,600 and 12,000.")
        if entry_interval_seconds < 600:
            raise ValueError("Autonomous entry interval must be at least ten minutes.")
        self.catalog_client = catalog_client
        self.market_client = market_client
        self.scanner_engine = scanner_engine
        self.selection_service = selection_service
        self.paper_execution_service = paper_execution_service
        self.gemini_interpreter = gemini_interpreter
        self.backtest_service = backtest_service
        self.strategy_research_service = strategy_research_service
        self.news_intelligence_service = news_intelligence_service
        self.max_pairs = max_pairs
        self.candle_limit = candle_limit
        self.snapshot_candle_limit = min(candle_limit, SNAPSHOT_CANDLE_LIMIT)
        self.entry_interval_seconds = entry_interval_seconds
        self.enabled = enabled
        self.audit_repository = audit_repository
        self.shadow_fee_bps_per_side = Decimal(shadow_fee_bps_per_side)
        self.shadow_slippage_bps_per_side = Decimal(shadow_slippage_bps_per_side)
        self.shadow_spread_cost_bps = Decimal(shadow_spread_cost_bps)
        self.last_audit_error: str | None = None

    def _append_shadow_candidate(
        self,
        target: list[dict],
        *,
        pair: str,
        ticker,
        now_ms: int,
        blocked_stage: str,
        rejection_reasons: list[str],
        strategy: str | None = None,
    ) -> None:
        """Record a priceable rejected candidate; never infer candidates from missing data."""
        price = getattr(ticker, "sell", None)
        source = "best_ask"
        try:
            entry_price = Decimal(str(price))
        except (InvalidOperation, TypeError, ValueError):
            entry_price = Decimal("0")
        if not entry_price.is_finite() or entry_price <= 0:
            source = "last"
            try:
                entry_price = Decimal(str(getattr(ticker, "last", "0")))
            except (InvalidOperation, TypeError, ValueError):
                return
        if not entry_price.is_finite() or entry_price <= 0:
            return
        target.append({
            "pair": pair,
            "strategy": strategy,
            "blocked_stage": blocked_stage,
            "rejection_reasons": [str(value)[:200] for value in rejection_reasons[:20]],
            "entry_price_jpy": str(entry_price),
            "entry_price_source": source,
            "generated_at_ms": int(now_ms),
            "fee_bps_per_side": str(self.shadow_fee_bps_per_side),
            "slippage_bps_per_side": str(self.shadow_slippage_bps_per_side),
            "spread_cost_bps": str(self.shadow_spread_cost_bps),
            "reference_notional_jpy": "10000",
        })

    @staticmethod
    def _candle_payload(candle) -> dict:
        payload = {}
        for field in (
            "pair", "interval", "open", "high", "low", "close", "volume",
            "timestamp", "is_closed",
        ):
            value = getattr(candle, field, None)
            if value is None:
                continue
            payload[field] = str(value) if field in {"open", "high", "low", "close", "volume"} else value
        return payload

    @staticmethod
    def _level_payload(level) -> dict:
        return {"price": str(level.price), "amount": str(level.amount)}

    @classmethod
    def _order_book_payload(cls, depth) -> dict:
        if depth is None:
            return {"state": "unavailable"}
        return {
            "state": "available",
            "timestamp_ms": depth.timestamp,
            "sequence_id": depth.sequence_id,
            "asks": [cls._level_payload(item) for item in depth.asks[:8]],
            "bids": [cls._level_payload(item) for item in depth.bids[:8]],
            "asks_over": str(depth.asks_over),
            "bids_under": str(depth.bids_under),
            "asks_under": str(depth.asks_under),
            "bids_over": str(depth.bids_over),
        }

    @staticmethod
    def _gemini_allows_python_review(analysis) -> bool:
        # Gemini supplies descriptive context, not a standalone execution veto.
        # Free-text data_gaps can describe non-critical caveats (for example, no
        # asset-specific headline). Actual missing order-book data is checked below,
        # and Python, walk-forward, and portfolio-risk gates remain authoritative.
        # Bearish/ranging markets may also contain valid reversion or dip-buy setups.
        return (
            analysis.market_bias in {"bullish", "bearish", "neutral"}
            and analysis.trend_state in {"uptrend", "downtrend", "range", "mixed"}
            and analysis.momentum_state in {"positive", "negative", "mixed"}
            and analysis.volatility_risk in {"low", "moderate", "high"}
            and analysis.liquidity_risk in {"low", "moderate"}
            and analysis.news_risk in {"low", "moderate"}
            and analysis.abstain is False
        )

    async def _load_snapshot_frames(self, pair: str, *, now_ms: int):
        """Retry only transient Supavisor connection-checkout failures."""
        for attempt in range(1, SNAPSHOT_DB_RETRY_ATTEMPTS + 1):
            try:
                return await self.backtest_service.load_frames(
                    pair, limit=self.snapshot_candle_limit, now_ms=now_ms
                )
            except OperationalError as exc:
                message = str(exc).lower()
                transient_checkout = (
                    "echeckouttimeout" in message
                    or "unable to check out connection" in message
                )
                if not transient_checkout or attempt >= SNAPSHOT_DB_RETRY_ATTEMPTS:
                    raise
                delay = SNAPSHOT_DB_RETRY_DELAYS_SECONDS[attempt - 1]
                LOGGER.warning(
                    "Market snapshot database checkout timed out; retrying candle read "
                    "(pair=%s attempt=%d/%d delay_seconds=%.1f)",
                    pair,
                    attempt,
                    SNAPSHOT_DB_RETRY_ATTEMPTS,
                    delay,
                )
                await asyncio.sleep(delay)

    async def _build_market_snapshot(
        self, pair: str, ticker, *, now_ms: int,
        frames: dict[str, list] | None = None,
        articles: list | None = None,
    ):
        if frames is None:
            frames = await self._load_snapshot_frames(pair, now_ms=now_ms)
        required = ("1min", "5min", "15min")
        missing = [interval for interval in required if len(frames.get(interval, [])) < 60]
        if missing:
            raise LookupError("insufficient_closed_candles:" + ",".join(missing))

        latest_1m = frames["1min"][-1]
        latest_1m_close_ms = latest_1m.timestamp + 60_000
        latest_1m_age_ms = now_ms - latest_1m_close_ms
        if latest_1m_age_ms < 0:
            raise LookupError("latest_1min_candle_close_is_in_future")
        if latest_1m_age_ms > MAX_LATEST_1M_CANDLE_AGE_MS:
            raise LookupError(
                "stale_1min_candle:"
                f"age_seconds={latest_1m_age_ms // 1000}:limit_seconds=300"
            )

        depth = None
        try:
            depth = await self.market_client.get_depth(pair)
        except Exception:
            # The unavailable state is explicit; Python's final microstructure gate still blocks it.
            depth = None

        recent_articles = articles
        if recent_articles is None:
            recent_articles = await self.strategy_research_service.news_repository.list_recent(
                limit=50
            )
        else:
            # The shared 200-article snapshot preserves the old Gemini window:
            # list_recent(limit=50) is the first 50 rows of the same ordered query.
            recent_articles = recent_articles[:50]
        base_asset = pair.split("_", 1)[0].upper()
        relevant = [
            article for article in recent_articles
            if base_asset in article.asset_symbols
            or article.event_category in {"macro", "regulatory", "exchange_outage", "security_incident"}
        ][:12]

        ticker_payload = {
            "pair": ticker.pair,
            "sell": str(ticker.sell),
            "buy": str(ticker.buy),
            "high": str(ticker.high),
            "low": str(ticker.low),
            "open": str(ticker.open),
            "last": str(ticker.last),
            "volume_24h": str(ticker.vol),
            "timestamp_ms": ticker.timestamp,
        }
        news_payload = [
            {
                "source": article.source_name,
                "title": article.title[:500],
                "summary": article.summary[:700],
                "published_at_ms": article.published_at_ms,
                "fetched_at_ms": article.fetched_at_ms,
                "event_category": article.event_category,
                "impact": article.impact,
                "sentiment": article.sentiment,
                "asset_symbols": article.asset_symbols,
            }
            for article in relevant
        ]
        snapshot = {
            "as_of_timestamp_ms": now_ms,
            "pair": pair,
            "quote_currency": "JPY",
            "ticker": ticker_payload,
            "order_book": self._order_book_payload(depth),
            "closed_candles": {
                interval: [
                    self._candle_payload(item)
                    for item in frames[interval][-60:]
                ]
                for interval in required
            },
            "recent_news": news_payload,
            "data_policy": (
                "Raw closed OHLCV candles and public market snapshots. Missing order book or news "
                "must be treated as unknown, never inferred as safe."
            ),
        }
        return snapshot

    async def run_cycle(self, *, now_ms: int) -> PaperAutoEntryCycleResponse:
        """Refresh news, run one decision cycle, and persist its private audit record."""
        if self.enabled and self.news_intelligence_service is not None:
            try:
                news_result = await self.news_intelligence_service.refresh()
                if news_result.failed_source_count:
                    LOGGER.warning(
                        "Paper-entry news refresh completed with failed_sources=%d",
                        news_result.failed_source_count,
                    )
            except NewsRefreshCooldownError:
                # Another refresh (for example the scheduled runner) just completed.
                pass
            except Exception as exc:
                # The strategy service still fails closed if stored news is stale.
                LOGGER.warning(
                    "Paper-entry news refresh failed (%s)",
                    type(exc).__name__,
                )
        response = await self._run_cycle(now_ms=now_ms)
        self.last_audit_error = None
        if self.audit_repository is not None:
            try:
                response.decision_audit_id = (
                    await self.audit_repository.record_auto_entry_decision(response)
                )
            except Exception as exc:
                # Audit persistence must not rewrite a completed paper execution outcome.
                self.last_audit_error = type(exc).__name__
                LOGGER.warning(
                    "Paper-entry decision audit persistence failed (%s)",
                    self.last_audit_error,
                )
        return response

    async def _run_cycle(self, *, now_ms: int) -> PaperAutoEntryCycleResponse:
        if not self.enabled:
            return PaperAutoEntryCycleResponse(
                state="disabled",
                generated_at_ms=now_ms,
                rejection_reasons=["autonomous_paper_entry_disabled"],
            )
        if self.gemini_interpreter is None or not self.gemini_interpreter.is_configured:
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
                analysis_order="gemini_then_python",
                rejection_reasons=["gemini_primary_analyst_not_configured"],
            )

        pairs, statuses, tickers = await asyncio.gather(
            self.catalog_client.get_pairs(),
            self.catalog_client.get_statuses(),
            self.market_client.get_tickers(quote_currency="JPY"),
        )
        scan = self.scanner_engine.scan(
            pairs,
            statuses,
            tickers,
            quote_currency="JPY",
            limit=200,
            now_ms=now_ms,
        )
        eligible = [
            item for item in scan.candidates
            if item.state == "eligible"
        ]
        if not eligible:
            rejection_counts = Counter(
                reason
                for candidate in scan.candidates
                for reason in getattr(candidate, "rejection_reasons", [])
            )
            rejection_summary = ",".join(
                f"{reason}:{count}"
                for reason, count in rejection_counts.most_common(8)
            ) or "unavailable"
            candidate_samples = ";".join(
                f"{getattr(candidate, 'pair', 'unknown')}="
                f"{'|'.join(getattr(candidate, 'rejection_reasons', [])[:5]) or 'no_reason'}"
                for candidate in scan.candidates[:5]
            ) or "none"
            LOGGER.warning(
                "Paper auto-entry scanner found no eligible pairs: universe=%d "
                "tickers=%d returned=%d rejected=%d top_reasons=%s samples=%s",
                int(getattr(scan, "universe_count", len(scan.candidates)) or 0),
                int(getattr(scan, "ticker_count", len(tickers)) or 0),
                len(scan.candidates),
                int(getattr(scan, "rejected_count", len(scan.candidates)) or 0),
                rejection_summary,
                candidate_samples,
            )
        # Do not silently trade from a partial universe. The scanner currently returns
        # at most 200 rows; if the exchange catalogue is larger, expand the scanner
        # limit before enabling entries for that larger catalogue.
        scanned_universe_count = getattr(scan, "universe_count", len(scan.candidates))
        if scanned_universe_count > len(scan.candidates):
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
                scanner_eligible_pairs=scan.eligible_count,
                rejection_reasons=["scanner_universe_truncated_all_pairs_not_researched"],
            )
        # Likewise, never choose from a partial eligible list when deployment capacity
        # is configured below the number of eligible pairs.
        if len(eligible) > self.max_pairs:
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
                scanner_eligible_pairs=scan.eligible_count,
                rejection_reasons=[
                    f"eligible_universe_exceeds_research_capacity:{len(eligible)}:{self.max_pairs}"
                ],
            )
        if not eligible:
            return PaperAutoEntryCycleResponse(
                state="no_eligible_candidates",
                generated_at_ms=now_ms,
                scanner_eligible_pairs=scan.eligible_count,
                rejection_reasons=["scanner_returned_no_eligible_jpy_spot_pairs"],
            )

        ticker_by_pair = {item.pair.lower(): item for item in tickers}
        pair_metadata = {item.name.lower(): item for item in pairs}
        news_repository = getattr(self.strategy_research_service, "news_repository", None)
        news_articles = None
        if news_repository is not None:
            try:
                # One ordered 200-article read feeds both the 50-item Gemini view
                # and the Python news guard for every candidate in this cycle.
                news_articles = await news_repository.list_recent(limit=200)
            except Exception as exc:
                return PaperAutoEntryCycleResponse(
                    state="no_trade",
                    generated_at_ms=now_ms,
                    scanner_eligible_pairs=scan.eligible_count,
                    rejection_reasons=[f"news_snapshot_load_failed:{type(exc).__name__}"],
                )
        gemini_assessments = []
        python_validations = []
        python_approved_pairs = []
        python_approved_strategies = {}
        rejections = []
        shadow_candidates = []

        # Stage 1: Gemini sees the bounded raw snapshot before Python strategy analysis.
        for item in eligible:
            pair = item.pair
            ticker = ticker_by_pair.get(pair.lower())
            if ticker is None:
                rejections.append(f"ticker_missing:{pair}")
                continue
            try:
                frames = await self._load_snapshot_frames(pair, now_ms=now_ms)
                snapshot = await self._build_market_snapshot(
                    pair, ticker, now_ms=now_ms, frames=frames,
                    articles=news_articles,
                )
            except LookupError as exc:
                # Missing closed history is specific to this pair. Skip it and
                # continue evaluating other scanner-eligible markets.
                rejections.append(
                    f"market_snapshot_unavailable:{pair}:{str(exc)[:160]}"
                )
                continue
            except Exception as exc:
                return PaperAutoEntryCycleResponse(
                    state="no_trade",
                    generated_at_ms=now_ms,
                    scanner_eligible_pairs=scan.eligible_count,
                    pairs_evaluated=len(gemini_assessments),
                    analysis_order="gemini_then_python",
                    gemini_assessments=gemini_assessments,
                    python_validations=python_validations,
                    rejection_reasons=[
                        f"market_snapshot_build_failed:{pair}:{type(exc).__name__}"
                    ],
                )

            try:
                gemini_result = await self.gemini_interpreter.analyze_market(snapshot)
            except Exception as exc:
                provider_error_type = getattr(exc, "provider_error_type", None)
                if not provider_error_type and exc.__cause__ is not None:
                    provider_error_type = type(exc.__cause__).__name__
                http_status_code = getattr(exc, "http_status_code", None)
                validation_fields = getattr(exc, "validation_error_fields", [])
                primary_provider_error_type = getattr(exc, "primary_provider_error_type", None)
                primary_http_status_code = getattr(exc, "primary_http_status_code", None)
                fallback_model = getattr(exc, "fallback_model", None)
                failure_parts = [
                    "gemini_primary_analysis_failed",
                    type(exc).__name__,
                ]
                if provider_error_type:
                    failure_parts.append(str(provider_error_type)[:80])
                if (
                    isinstance(http_status_code, int)
                    and not isinstance(http_status_code, bool)
                    and 100 <= http_status_code <= 599
                ):
                    failure_parts.append(f"http_{http_status_code}")
                if primary_provider_error_type:
                    failure_parts.append(f"primary_{str(primary_provider_error_type)[:60]}")
                if (
                    isinstance(primary_http_status_code, int)
                    and not isinstance(primary_http_status_code, bool)
                    and 100 <= primary_http_status_code <= 599
                ):
                    failure_parts.append(f"primary_http_{primary_http_status_code}")
                if isinstance(fallback_model, str) and fallback_model:
                    failure_parts.append(f"fallback_{fallback_model[:80]}")
                # Field paths and provider chain details are safe diagnostics; never include
                # rejected values, request/response bodies or credentials.
                for item in validation_fields[:3]:
                    if not isinstance(item, dict):
                        continue
                    field = str(item.get("field", ""))[:60]
                    error_type = str(item.get("error_type", ""))[:40]
                    if field and error_type:
                        failure_parts.append(f"field_{field}_{error_type}")
                for item in getattr(self.gemini_interpreter, "last_provider_errors", [])[:4]:
                    if not isinstance(item, dict):
                        continue
                    provider = str(item.get("provider", "unknown"))[:24]
                    provider_error = str(item.get("error_type", "unknown"))[:40]
                    model = str(item.get("model", ""))[:60]
                    status = item.get("http_status_code")
                    provider_part = f"provider_{provider}_{provider_error}"
                    if model:
                        provider_part += f"_{model}"
                    if isinstance(status, int) and 100 <= status <= 599:
                        provider_part += f"_http_{status}"
                    failure_parts.append(provider_part)
                self._append_shadow_candidate(
                    shadow_candidates,
                    pair=pair,
                    ticker=ticker,
                    now_ms=now_ms,
                    blocked_stage="provider",
                    rejection_reasons=[":".join(failure_parts)],
                )
                return PaperAutoEntryCycleResponse(
                    state="no_trade",
                    generated_at_ms=now_ms,
                    scanner_eligible_pairs=scan.eligible_count,
                    pairs_evaluated=len(gemini_assessments) + 1,
                    analysis_order="gemini_then_python",
                    gemini_assessments=gemini_assessments,
                    python_validations=python_validations,
                    shadow_candidates=shadow_candidates,
                    rejection_reasons=[":".join(failure_parts)],
                )

            assessment = {
                "pair": pair,
                **gemini_result.model_dump(mode="json"),
                "model_used": getattr(self.gemini_interpreter, "last_model_used", None)
                or getattr(self.gemini_interpreter, "model", None),
                "fallback_used": bool(
                    getattr(self.gemini_interpreter, "last_fallback_used", False)
                ),
            }
            provider_errors = getattr(
                self.gemini_interpreter, "last_provider_errors", []
            )
            primary_model = getattr(self.gemini_interpreter, "model", None)
            primary_error = next(
                (
                    item for item in provider_errors
                    if isinstance(item, dict)
                    and item.get("model") == primary_model
                    and item.get("error_type")
                ),
                None,
            )
            if primary_error is not None:
                assessment["primary_error_type"] = str(
                    primary_error["error_type"]
                )[:80]
                status_code = primary_error.get("http_status_code")
                if (
                    isinstance(status_code, int)
                    and not isinstance(status_code, bool)
                    and 100 <= status_code <= 599
                ):
                    assessment["primary_http_status_code"] = status_code
            gemini_assessments.append(assessment)
            if (
                not self._gemini_allows_python_review(gemini_result)
                or snapshot["order_book"].get("state") != "available"
            ):
                reason = f"gemini_market_context_not_suitable_for_long_spot:{pair}"
                rejections.append(reason)
                self._append_shadow_candidate(
                    shadow_candidates,
                    pair=pair,
                    ticker=ticker,
                    now_ms=now_ms,
                    blocked_stage="gemini",
                    rejection_reasons=[reason],
                )
                continue

            # Use the exchange's current pair-specific taker fee when available.
            # Fall back to the configured conservative assumption if metadata is absent.
            pair_info = pair_metadata.get(pair.lower())
            taker_fee_rate = getattr(pair_info, "taker_fee_rate_quote", None)
            fee_bps_per_side = None
            fee_source = "configured_assumption"
            if taker_fee_rate is not None:
                parsed_fee_rate = Decimal(str(taker_fee_rate))
                if parsed_fee_rate.is_finite() and parsed_fee_rate >= 0:
                    fee_bps_per_side = parsed_fee_rate * Decimal("10000")
                    fee_source = "bitbank_pair_metadata"

            # Stage 2: Python independently recomputes multi-timeframe indicators and strategy rules.
            try:
                python_result = await self.strategy_research_service.research(
                    pair,
                    limit=250,
                    now_ms=now_ms,
                    preloaded_frames=frames,
                    preloaded_articles=news_articles,
                    fee_bps_per_side=fee_bps_per_side,
                    fee_source=fee_source,
                )
            except Exception as exc:
                python_validations.append({
                    "pair": pair,
                    "state": "error",
                    "error_type": type(exc).__name__,
                    "passing_strategies": [],
                })
                reason = f"python_strategy_analysis_failed:{pair}"
                rejections.append(reason)
                self._append_shadow_candidate(
                    shadow_candidates,
                    pair=pair,
                    ticker=ticker,
                    now_ms=now_ms,
                    blocked_stage="python",
                    rejection_reasons=[reason],
                )
                continue

            passing = [
                candidate.strategy
                for candidate in python_result.candidates
                if candidate.state == "research_candidate"
                and not candidate.rejection_reasons
            ]
            python_ok = python_result.news_guard.state == "clear" and bool(passing)
            python_validations.append({
                "pair": pair,
                "state": "passed" if python_ok else "rejected",
                "news_guard_state": python_result.news_guard.state,
                "passing_strategies": passing,
                "rejection_reasons": sorted({
                    reason
                    for candidate in python_result.candidates
                    for reason in candidate.rejection_reasons
                }),
            })
            if python_ok:
                python_approved_pairs.append(pair)
                python_approved_strategies[pair] = set(passing)
            else:
                reason = f"python_strategy_validation_failed:{pair}"
                rejections.append(reason)
                strategy_candidates = list(python_result.candidates)
                if strategy_candidates:
                    for strategy_candidate in strategy_candidates:
                        strategy_reasons = (
                            list(strategy_candidate.rejection_reasons)
                            or python_validations[-1]["rejection_reasons"]
                            or [reason]
                        )
                        if python_result.news_guard.state != "clear":
                            strategy_reasons.append("news_guard_not_clear")
                        self._append_shadow_candidate(
                            shadow_candidates,
                            pair=pair,
                            ticker=ticker,
                            now_ms=now_ms,
                            blocked_stage="python",
                            rejection_reasons=strategy_reasons,
                            strategy=strategy_candidate.strategy,
                        )
                else:
                    self._append_shadow_candidate(
                        shadow_candidates,
                        pair=pair,
                        ticker=ticker,
                        now_ms=now_ms,
                        blocked_stage="python",
                        rejection_reasons=(
                            python_validations[-1]["rejection_reasons"] or [reason]
                        ),
                    )

        if not python_approved_pairs:
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
                scanner_eligible_pairs=scan.eligible_count,
                pairs_evaluated=len(gemini_assessments),
                analysis_order="gemini_then_python",
                gemini_assessments=gemini_assessments,
                python_validations=python_validations,
                shadow_candidates=shadow_candidates,
                rejection_reasons=rejections or ["no_pair_passed_gemini_and_python_analysis"],
            )

        selection = await self.selection_service.select(
            python_approved_pairs,
            pair_metadata=pair_metadata,
            total_scanner_eligible_pairs=scan.eligible_count,
            limit=self.candle_limit,
        )
        selected_pair = selection.selected_pair
        selected_strategy = selection.selected_strategy
        selected_candidate = next(
            (
                candidate for candidate in selection.candidates
                if candidate.pair == selected_pair
                and candidate.state == "passed"
                and candidate.selected_strategy == selected_strategy
            ),
            None,
        )
        selection_is_approved = (
            selection.status == "selected"
            and selection.no_trade_recommendation is False
            and selected_pair is not None
            and selected_strategy is not None
            and selected_candidate is not None
            and selected_pair in python_approved_strategies
            and selected_strategy in python_approved_strategies[selected_pair]
        )
        if not selection_is_approved:
            for approved_pair in python_approved_pairs:
                approved_ticker = ticker_by_pair.get(approved_pair.lower())
                for approved_strategy in sorted(python_approved_strategies[approved_pair]):
                    self._append_shadow_candidate(
                        shadow_candidates,
                        pair=approved_pair,
                        ticker=approved_ticker,
                        now_ms=now_ms,
                        blocked_stage="walk_forward",
                        rejection_reasons=[
                            "walk_forward_selector_recommended_no_trade_or_strategy_not_selected"
                        ],
                        strategy=approved_strategy,
                    )
            return PaperAutoEntryCycleResponse(
                state="no_trade",
                generated_at_ms=now_ms,
                scanner_eligible_pairs=scan.eligible_count,
                pairs_evaluated=selection.pairs_evaluated,
                selection_status=selection.status,
                analysis_order="gemini_then_python",
                gemini_assessments=gemini_assessments,
                python_validations=python_validations,
                shadow_candidates=shadow_candidates,
                rejection_reasons=rejections + [
                    "walk_forward_selector_recommended_no_trade_or_strategy_not_python_approved"
                ],
            )

        for approved_pair in python_approved_pairs:
            approved_ticker = ticker_by_pair.get(approved_pair.lower())
            for approved_strategy in sorted(python_approved_strategies[approved_pair]):
                if approved_pair == selected_pair and approved_strategy == selected_strategy:
                    continue
                rejection_reason = (
                    "walk_forward_selected_another_strategy_for_same_pair"
                    if approved_pair == selected_pair
                    else "walk_forward_selected_another_pair_or_strategy"
                )
                self._append_shadow_candidate(
                    shadow_candidates,
                    pair=approved_pair,
                    ticker=approved_ticker,
                    now_ms=now_ms,
                    blocked_stage="walk_forward",
                    rejection_reasons=[rejection_reason],
                    strategy=approved_strategy,
                )

        interval_ms = self.entry_interval_seconds * 1000
        cycle_bucket = now_ms // interval_ms
        idempotency_key = (
            f"auto-entry:{selected_pair}:{selected_strategy}:{cycle_bucket}"
        )[:128]
        execution = await self.paper_execution_service.execute_entry(
            PaperEntryRequest(
                pair=selected_pair,
                strategy=selected_strategy,
                idempotency_key=idempotency_key,
            ),
            now_ms=now_ms,
        )
        if execution.state == "blocked":
            self._append_shadow_candidate(
                shadow_candidates,
                pair=selected_pair,
                ticker=ticker_by_pair.get(selected_pair.lower()),
                now_ms=now_ms,
                blocked_stage="execution",
                rejection_reasons=execution.rejection_reasons,
                strategy=selected_strategy,
            )
        if execution.state == "filled":
            state = "filled"
        elif execution.state == "already_processed":
            state = "already_processed"
        else:
            state = "blocked"
        return PaperAutoEntryCycleResponse(
            state=state,
            generated_at_ms=now_ms,
            scanner_eligible_pairs=scan.eligible_count,
            pairs_evaluated=selection.pairs_evaluated,
            selected_pair=selected_pair,
            selected_strategy=selected_strategy,
            selection_status=selection.status,
            paper_execution=execution,
            analysis_order="gemini_then_python",
            gemini_assessments=gemini_assessments,
            python_validations=python_validations,
            shadow_candidates=shadow_candidates,
            rejection_reasons=rejections + execution.rejection_reasons,
        )
