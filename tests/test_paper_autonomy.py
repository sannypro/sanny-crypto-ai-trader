from decimal import Decimal
from types import SimpleNamespace

import pytest

from sanny_crypto.intelligence.gemini import (
    GeminiInterpretationError,
    GeminiPrimaryMarketAnalysis,
)
from sanny_crypto.paper.autonomy import PaperAutoEntryService
from sanny_crypto.paper.models import PaperExecutionOutcome

NOW = 1_800_000_000_000


class FakeCatalog:
    async def get_pairs(self):
        return [SimpleNamespace(
            name="btc_jpy",
            taker_fee_rate_quote=Decimal("0.0010"),
        )]

    async def get_statuses(self):
        return [SimpleNamespace(pair="btc_jpy")]


class FakeCandle:
    def __init__(self, pair, interval, timestamp):
        self.pair = pair
        self.interval = interval
        self.open = Decimal("100")
        self.high = Decimal("102")
        self.low = Decimal("99")
        self.close = Decimal("101")
        self.volume = Decimal("10")
        self.timestamp = timestamp
        self.is_closed = True


class FakeDepth:
    pair = "btc_jpy"
    timestamp = NOW
    sequence_id = "seq-1"
    asks = [SimpleNamespace(price=Decimal("102"), amount=Decimal("5"))]
    bids = [SimpleNamespace(price=Decimal("100"), amount=Decimal("5"))]
    asks_over = Decimal("0")
    bids_under = Decimal("0")
    asks_under = Decimal("0")
    bids_over = Decimal("0")


class FakeMarket:
    def __init__(self):
        self.depth_calls = 0

    async def get_tickers(self, quote_currency=None):
        return [
            SimpleNamespace(
                pair="btc_jpy",
                sell=Decimal("102"),
                buy=Decimal("100"),
                high=Decimal("105"),
                low=Decimal("95"),
                open=Decimal("98"),
                last=Decimal("101"),
                vol=Decimal("1000"),
                timestamp=NOW,
            ),
            SimpleNamespace(
                pair="xrp_jpy",
                sell=Decimal("102"),
                buy=Decimal("100"),
                high=Decimal("105"),
                low=Decimal("95"),
                open=Decimal("98"),
                last=Decimal("101"),
                vol=Decimal("1000"),
                timestamp=NOW,
            )        ]

    async def get_depth(self, pair):
        self.depth_calls += 1
        return FakeDepth()


class FakeBacktest:
    def __init__(self):
        self.load_limits = []

    async def load_frames(self, pair, *, limit, now_ms):
        self.load_limits.append((pair, limit))
        return {
            interval: [
                FakeCandle(pair, interval, NOW - 60_000 * (60-index))
                for index in range(60)
            ]
            for interval in ("1min", "5min", "15min")
        }


class FakeNewsRepository:
    def __init__(self):
        self.calls = []

    async def list_recent(self, *, limit=50, asset=None, impact=None):
        self.calls.append(limit)
        return []


class FakeGemini:
    def __init__(self, *, bias="bullish", calls=None, data_gaps=None):
        self.is_configured = True
        self.bias = bias
        self.data_gaps = data_gaps or []
        self.last_model_used = "gemini-test-model"
        self.last_fallback_used = False
        self.calls = []
        self.events = calls if calls is not None else []

    async def analyze_market(self, snapshot):
        self.events.append("gemini")
        self.calls.append(snapshot)
        return GeminiPrimaryMarketAnalysis(
            market_bias=self.bias,
            trend_state="uptrend" if self.bias == "bullish" else "mixed",
            momentum_state="positive" if self.bias == "bullish" else "mixed",
            volatility_risk="moderate",
            liquidity_risk="low",
            news_risk="low",
            thesis="The supplied raw market data shows a positive directional structure.",
            observations=["The 1m, 5m and 15m closed candles show aligned direction."],
            risk_flags=[],
            data_gaps=self.data_gaps,
            abstain=False,
        )


class FakeStrategyResearchService:
    def __init__(self, *, approved=True, calls=None, strategy="trend_pullback"):
        self.approved = approved
        self.calls = calls if calls is not None else []
        self.strategy = strategy
        self.research_kwargs = []
        self.news_repository = FakeNewsRepository()

    async def research(
        self, pair, *, limit, now_ms, fee_bps_per_side=None,
        fee_source="configured_assumption", preloaded_frames=None, preloaded_articles=None,
    ):
        self.research_kwargs.append({
            "pair": pair,
            "fee_bps_per_side": fee_bps_per_side,
            "fee_source": fee_source,
            "preloaded_frame_counts": {
                interval: len(rows) for interval, rows in (preloaded_frames or {}).items()
            },
            "preloaded_article_count": len(preloaded_articles or []),
        })
        self.calls.append("python")
        return SimpleNamespace(
            news_guard=SimpleNamespace(state="clear"),
            candidates=[
                SimpleNamespace(
                    strategy=self.strategy,
                    state="research_candidate" if self.approved else "rejected",
                    rejection_reasons=[] if self.approved else ["1min_ema_alignment_not_bullish"],
                )
            ],
        )


class FakeSelectionService:
    def __init__(
        self, *, approved=True, calls=None, selected_pair="btc_jpy",
        selected_strategy="trend_pullback",
    ):
        self.approved = approved
        self.calls = calls if calls is not None else []
        self.selected_pair = selected_pair
        self.selected_strategy = selected_strategy

    async def select(self, pairs, **kwargs):
        self.calls.append("walkforward")
        if not self.approved:
            return SimpleNamespace(
                status="no_strategy_passed",
                no_trade_recommendation=True,
                selected_pair=None,
                selected_strategy=None,
                candidates=[],
                pairs_evaluated=len(pairs),
            )
        return SimpleNamespace(
            status="selected",
            no_trade_recommendation=False,
            selected_pair=self.selected_pair,
            selected_strategy=self.selected_strategy,
            candidates=[
                SimpleNamespace(
                    pair=self.selected_pair,
                    state="passed",
                    selected_strategy=self.selected_strategy,
                )
            ],
            pairs_evaluated=len(pairs),
        )


class FakePaperExecutionService:
    def __init__(self, state="filled", calls=None):
        self.state = state
        self.requests = []
        self.calls = calls if calls is not None else []

    async def execute_entry(self, request, *, now_ms):
        self.calls.append("execution")
        self.requests.append((request, now_ms))
        return PaperExecutionOutcome(
            state=self.state,
            pair=request.pair.lower(),
            strategy=request.strategy,
            generated_at_ms=now_ms,
            rejection_reasons=[] if self.state != "blocked" else ["portfolio_risk_blocked"],
        )


def make_service(
    *,
    gemini_bias="bullish",
    python_approved=True,
    walkforward_approved=True,
    execution_state="filled",
    calls=None,
    gemini_data_gaps=None,
    selected_pair="btc_jpy",
    selected_strategy="trend_pullback",
):
    scanner = SimpleNamespace(
        scan=lambda *args, **kwargs: SimpleNamespace(
            candidates=[SimpleNamespace(pair="btc_jpy", state="eligible")],
            eligible_count=1,
        )
    )
    selection = FakeSelectionService(
        approved=walkforward_approved, calls=calls, selected_pair=selected_pair,
        selected_strategy=selected_strategy,
    )
    execution = FakePaperExecutionService(state=execution_state, calls=calls)
    gemini = FakeGemini(bias=gemini_bias, calls=calls, data_gaps=gemini_data_gaps)
    strategy_research = FakeStrategyResearchService(
        approved=python_approved, calls=calls, strategy=selected_strategy
    )
    market = FakeMarket()
    service = PaperAutoEntryService(
        catalog_client=FakeCatalog(),
        market_client=market,
        scanner_engine=scanner,
        selection_service=selection,
        paper_execution_service=execution,
        gemini_interpreter=gemini,
        backtest_service=FakeBacktest(),
        strategy_research_service=strategy_research,
        max_pairs=3,
        candle_limit=12000,
        entry_interval_seconds=3600,
        enabled=True,
    )
    return service, gemini, selection, execution, market


@pytest.mark.asyncio
async def test_news_refresh_runs_before_autonomous_entry_analysis():
    calls = []
    service, gemini, selection, execution, market = make_service(calls=calls)

    class FakeNewsRefresh:
        async def refresh(self):
            calls.append("news")
            return SimpleNamespace(failed_source_count=0)

    service.news_intelligence_service = FakeNewsRefresh()
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assert calls == ["news", "gemini", "python", "walkforward", "execution"]


@pytest.mark.asyncio
async def test_auto_entry_runs_gemini_then_python_then_walkforward_then_paper_execution():
    calls = []
    service, gemini, selection, execution, market = make_service(calls=calls)
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assert result.analysis_order == "gemini_then_python"
    assert result.gemini_assessments[0]["model_used"] == "gemini-test-model"
    assert result.gemini_assessments[0]["fallback_used"] is False
    assert result.selected_pair == "btc_jpy"
    assert result.selected_strategy == "trend_pullback"
    assert calls == ["gemini", "python", "walkforward", "execution"]
    assert len(gemini.calls) == 1
    assert gemini.calls[0]["pair"] == "btc_jpy"
    assert service.backtest_service.load_limits == [("btc_jpy", 250)]
    assert gemini.calls[0]["closed_candles"]["1min"]
    assert market.depth_calls == 1
    assert service.strategy_research_service.research_kwargs == [{
        "pair": "btc_jpy",
        "fee_bps_per_side": Decimal("10.0000"),
        "fee_source": "bitbank_pair_metadata",
        "preloaded_frame_counts": {"1min": 60, "5min": 60, "15min": 60},
        "preloaded_article_count": 0,
    }]
    assert service.strategy_research_service.news_repository.calls == [200]
    request, used_now = execution.requests[0]
    assert request.pair == "btc_jpy"
    assert request.strategy == "trend_pullback"
    assert request.idempotency_key == f"auto-entry:btc_jpy:trend_pullback:{NOW // 3_600_000}"
    assert used_now == NOW


@pytest.mark.asyncio
async def test_missing_history_skips_one_pair_and_continues_to_next_candidate():
    calls = []
    service, gemini, selection, execution, market = make_service(
        calls=calls, selected_pair="xrp_jpy"
    )
    service.scanner_engine.scan = lambda *args, **kwargs: SimpleNamespace(
        candidates=[
            SimpleNamespace(pair="btc_jpy", state="eligible"),
            SimpleNamespace(pair="xrp_jpy", state="eligible"),
        ],
        eligible_count=2,
    )
    original_load_frames = service.backtest_service.load_frames

    async def load_frames_with_btc_gap(pair, *, limit, now_ms):
        frames = await original_load_frames(pair, limit=limit, now_ms=now_ms)
        if pair == "btc_jpy":
            frames["15min"] = []
        return frames

    service.backtest_service.load_frames = load_frames_with_btc_gap
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assert result.selected_pair == "xrp_jpy"
    assert result.gemini_assessments[0]["pair"] == "xrp_jpy"
    assert any(
        reason.startswith("market_snapshot_unavailable:btc_jpy:insufficient_closed_candles")
        for reason in result.rejection_reasons
    )
    assert calls == ["gemini", "python", "walkforward", "execution"]
    assert len(gemini.calls) == 1
    assert gemini.calls[0]["pair"] == "xrp_jpy"
    assert len(execution.requests) == 1


@pytest.mark.asyncio
async def test_gemini_bearish_context_allows_python_to_research_dip_buying():
    calls = []
    service, gemini, selection, execution, market = make_service(
        gemini_bias="bearish", selected_strategy="dip_buying", calls=calls
    )
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assert result.gemini_assessments[0]["market_bias"] == "bearish"
    assert result.python_validations[0]["passing_strategies"] == ["dip_buying"]
    assert result.selected_strategy == "dip_buying"
    assert calls == ["gemini", "python", "walkforward", "execution"]
    assert execution.requests[0][0].strategy == "dip_buying"


@pytest.mark.asyncio
async def test_python_strategy_rejection_blocks_walkforward_and_execution():
    calls = []
    service, gemini, selection, execution, market = make_service(
        python_approved=False, calls=calls
    )
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert result.python_validations[0]["state"] == "rejected"
    assert calls == ["gemini", "python"]
    assert execution.requests == []


@pytest.mark.asyncio
async def test_walkforward_must_still_pass_after_both_analysts():
    calls = []
    service, gemini, selection, execution, market = make_service(
        walkforward_approved=False, calls=calls
    )
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert calls == ["gemini", "python", "walkforward"]
    assert execution.requests == []


@pytest.mark.asyncio
async def test_auto_entry_preserves_portfolio_risk_block_result():
    service, gemini, selection, execution, market = make_service(execution_state="blocked")
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "blocked"
    assert result.rejection_reasons == ["portfolio_risk_blocked"]
    assert len(execution.requests) == 1


@pytest.mark.asyncio
async def test_auto_entry_fails_closed_when_gemini_is_not_configured():
    service, gemini, selection, execution, market = make_service()
    gemini.is_configured = False

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert "gemini_primary_analyst_not_configured" in result.rejection_reasons
    assert execution.requests == []


@pytest.mark.asyncio
async def test_auto_entry_logs_scanner_rejection_reasons_when_no_pairs_are_eligible(caplog):
    service, gemini, selection, execution, market = make_service()
    service.scanner_engine.scan = lambda *args, **kwargs: SimpleNamespace(
        candidates=[
            SimpleNamespace(
                pair="btc_jpy",
                state="rejected",
                rejection_reasons=["ticker_stale", "turnover_below_minimum"],
            )
        ],
        eligible_count=0,
        rejected_count=1,
        universe_count=1,
        ticker_count=1,
    )

    with caplog.at_level("WARNING"):
        result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_eligible_candidates"
    assert gemini.calls == []
    assert execution.requests == []
    assert "Paper auto-entry scanner found no eligible pairs" in caplog.text
    assert "ticker_stale:1" in caplog.text
    assert "turnover_below_minimum:1" in caplog.text
    assert "btc_jpy=ticker_stale|turnover_below_minimum" in caplog.text


def test_auto_entry_rejects_too_frequent_selector_cycles():
    with pytest.raises(ValueError, match="ten minutes"):
        PaperAutoEntryService(
            catalog_client=FakeCatalog(),
            market_client=FakeMarket(),
            scanner_engine=SimpleNamespace(),
            selection_service=FakeSelectionService(),
            paper_execution_service=FakePaperExecutionService(),
            gemini_interpreter=FakeGemini(),
            backtest_service=FakeBacktest(),
            strategy_research_service=FakeStrategyResearchService(),
            entry_interval_seconds=60,
        )


@pytest.mark.asyncio
async def test_noncritical_gemini_data_caveat_does_not_preempt_python_review():
    calls = []
    service, gemini, selection, execution, market = make_service(
        gemini_data_gaps=["No direct asset-specific news articles found for this pair."],
        calls=calls,
    )

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assert result.gemini_assessments[0]["data_gaps"] == [
        "No direct asset-specific news articles found for this pair."
    ]
    assert result.python_validations[0]["state"] == "passed"
    assert calls == ["gemini", "python", "walkforward", "execution"]
    assert len(execution.requests) == 1


@pytest.mark.asyncio
async def test_unavailable_order_book_blocks_python_even_if_gemini_misses_the_gap():
    calls = []
    service, gemini, selection, execution, market = make_service(calls=calls)

    async def missing_depth(pair):
        raise RuntimeError("order book unavailable")

    market.get_depth = missing_depth
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert gemini.calls[0]["order_book"]["state"] == "unavailable"
    assert result.python_validations == []
    assert calls == ["gemini"]
    assert execution.requests == []



@pytest.mark.asyncio
async def test_gemini_provider_status_is_reported_without_running_python_or_execution():
    calls = []
    service, gemini, selection, execution, market = make_service(calls=calls)

    class FailingGemini:
        is_configured = True

        async def analyze_market(self, snapshot):
            raise GeminiInterpretationError(
                "Gemini primary market analysis failed.",
                provider_error_type="ServerError",
                http_status_code=503,
            )

    service.gemini_interpreter = FailingGemini()
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert result.rejection_reasons == [
        "gemini_primary_analysis_failed:GeminiInterpretationError:ServerError:http_503"
    ]
    assert result.python_validations == []
    assert selection.calls == []
    assert execution.requests == []
    assert calls == []



@pytest.mark.asyncio
async def test_gemini_validation_failure_reports_safe_field_path_without_response_value():
    calls = []
    service, gemini, selection, execution, market = make_service(calls=calls)
    sensitive_value = "PRIVATE_GEMINI_RESPONSE_VALUE"

    class FailingGemini:
        is_configured = True

        async def analyze_market(self, snapshot):
            raise GeminiInterpretationError(
                "Gemini primary market analysis failed.",
                provider_error_type="ValidationError",
                validation_error_fields=[
                    {"field": "market_bias", "error_type": "literal_error"}
                ],
            )

    service.gemini_interpreter = FailingGemini()
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert result.rejection_reasons == [
        "gemini_primary_analysis_failed:GeminiInterpretationError:ValidationError:field_market_bias_literal_error"
    ]
    assert sensitive_value not in repr(result.rejection_reasons)
    assert selection.calls == []
    assert execution.requests == []



@pytest.mark.asyncio
async def test_stale_one_minute_candles_block_before_ai_and_python_calls():
    calls = []
    service, gemini, selection, execution, market = make_service(calls=calls)
    original_load_frames = service.backtest_service.load_frames

    async def load_frames_with_stale_one_minute(pair, *, limit, now_ms):
        frames = await original_load_frames(pair, limit=limit, now_ms=now_ms)
        frames["1min"][-1] = FakeCandle(pair, "1min", NOW - 10 * 60_000)
        return frames

    service.backtest_service.load_frames = load_frames_with_stale_one_minute
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert gemini.calls == []
    assert calls == []
    assert selection.calls == []
    assert execution.requests == []
    assert any("stale_1min_candle" in reason for reason in result.rejection_reasons)


@pytest.mark.asyncio
async def test_auto_entry_researches_all_eligible_jpy_pairs_before_walk_forward_selection():
    calls = []
    service, gemini, selection, execution, market = make_service(calls=calls)
    pairs = ["btc_jpy", "xrp_jpy", "eth_jpy", "ada_jpy"]
    service.max_pairs = 200

    async def get_pairs():
        return [
            SimpleNamespace(
                name=pair,
                taker_fee_rate_quote=Decimal("0.0012"),
                unit_amount=Decimal("0.0001"),
            )
            for pair in pairs
        ]

    async def get_statuses():
        return [
            SimpleNamespace(
                pair=pair,
                status="NORMAL",
                min_amount=Decimal("0.0001"),
            )
            for pair in pairs
        ]

    async def get_tickers(quote_currency=None):
        return [
            SimpleNamespace(
                pair=pair,
                sell=Decimal("102"),
                buy=Decimal("100"),
                high=Decimal("105"),
                low=Decimal("95"),
                open=Decimal("98"),
                last=Decimal("101"),
                vol=Decimal("1000"),
                timestamp=NOW,
            )
            for pair in pairs
        ]

    service.catalog_client.get_pairs = get_pairs
    service.catalog_client.get_statuses = get_statuses
    service.market_client.get_tickers = get_tickers
    service.scanner_engine.scan = lambda *args, **kwargs: SimpleNamespace(
        candidates=[
            SimpleNamespace(pair=pair, state="eligible")
            for pair in pairs
        ],
        eligible_count=len(pairs),
        universe_count=len(pairs),
    )

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assert result.scanner_eligible_pairs == len(pairs)
    assert result.pairs_evaluated == len(pairs)
    assert {item["pair"] for item in result.gemini_assessments} == set(pairs)
    assert {item["pair"] for item in result.python_validations} == set(pairs)
    assert len(gemini.calls) == len(pairs)
    assert market.depth_calls == len(pairs)
    assert calls.count("gemini") == len(pairs)
    assert calls.count("python") == len(pairs)
    assert service.strategy_research_service.news_repository.calls == [200]
    assert calls[-2:] == ["walkforward", "execution"]


@pytest.mark.asyncio
async def test_auto_entry_fails_closed_when_scanner_does_not_return_full_catalogue():
    service, gemini, selection, execution, market = make_service()
    service.scanner_engine.scan = lambda *args, **kwargs: SimpleNamespace(
        candidates=[SimpleNamespace(pair="btc_jpy", state="eligible")],
        eligible_count=1,
        universe_count=2,
    )

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert result.pairs_evaluated == 0
    assert result.rejection_reasons == [
        "scanner_universe_truncated_all_pairs_not_researched"
    ]
    assert gemini.calls == []
    assert selection.calls == []
    assert execution.requests == []



@pytest.mark.asyncio
async def test_successful_gemini_fallback_diagnostic_is_attached_to_pair_assessment():
    service, gemini, selection, execution, market = make_service()
    gemini.model = "gemini-3.8-flash"
    gemini.last_provider_errors = [{
        "provider": "gemini",
        "model": "gemini-3.8-flash",
        "error_type": "ServerError",
        "http_status_code": 503,
    }]

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assessment = result.gemini_assessments[0]
    assert assessment["model_used"] == "gemini-test-model"
    assert assessment["fallback_used"] is False
    assert assessment["primary_error_type"] == "ServerError"
    assert assessment["primary_http_status_code"] == 503
    assert execution.requests


@pytest.mark.asyncio
async def test_python_rejection_creates_a_priceable_shadow_candidate():
    service, _, _, execution, _ = make_service(python_approved=False)

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert len(result.shadow_candidates) == 1
    candidate = result.shadow_candidates[0]
    assert candidate["pair"] == "btc_jpy"
    assert candidate["blocked_stage"] == "python"
    assert candidate["strategy"] == "trend_pullback"
    assert candidate["entry_price_jpy"] == "102"
    assert candidate["entry_price_source"] == "best_ask"
    assert candidate["rejection_reasons"] == ["1min_ema_alignment_not_bullish"]
    assert execution.requests == []


@pytest.mark.asyncio
async def test_python_rejection_records_one_shadow_sample_per_strategy():
    service, _, _, execution, _ = make_service(python_approved=False)

    async def research_two_rejected_strategies(
        pair, *, limit, now_ms, fee_bps_per_side=None,
        fee_source="configured_assumption", preloaded_frames=None, preloaded_articles=None,
    ):
        return SimpleNamespace(
            news_guard=SimpleNamespace(state="clear", flags=[]),
            candidates=[
                SimpleNamespace(
                    strategy="trend_pullback",
                    state="rejected",
                    rejection_reasons=["1min_ema_alignment_not_bullish"],
                ),
                SimpleNamespace(
                    strategy="dip_buying",
                    state="rejected",
                    rejection_reasons=["15min_trend_not_bullish"],
                ),
            ],
        )

    service.strategy_research_service.research = research_two_rejected_strategies

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert len(result.shadow_candidates) == 2
    assert {
        item["strategy"] for item in result.shadow_candidates
    } == {"trend_pullback", "dip_buying"}
    assert all(item["blocked_stage"] == "python" for item in result.shadow_candidates)
    assert execution.requests == []


@pytest.mark.asyncio
async def test_unavailable_order_book_creates_shadow_candidate_without_python_review():
    service, _, _, execution, market = make_service()

    async def missing_depth(pair):
        raise RuntimeError("order book unavailable")

    market.get_depth = missing_depth
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert result.python_validations == []
    assert len(result.shadow_candidates) == 1
    assert result.shadow_candidates[0]["blocked_stage"] == "gemini"
    assert result.shadow_candidates[0]["pair"] == "btc_jpy"
    assert execution.requests == []


@pytest.mark.asyncio
async def test_walkforward_no_trade_creates_shadow_candidate_after_python_pass():
    service, _, _, execution, _ = make_service(
        walkforward_approved=False
    )

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert result.python_validations[0]["state"] == "passed"
    assert len(result.shadow_candidates) == 1
    assert result.shadow_candidates[0]["blocked_stage"] == "walk_forward"
    assert result.shadow_candidates[0]["strategy"] == "trend_pullback"
    assert execution.requests == []


@pytest.mark.asyncio
async def test_execution_block_creates_shadow_candidate_but_no_paper_fill():
    service, _, _, execution, _ = make_service(
        execution_state="blocked"
    )

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "blocked"
    assert len(result.shadow_candidates) == 1
    assert result.shadow_candidates[0]["blocked_stage"] == "execution"
    assert result.shadow_candidates[0]["pair"] == "btc_jpy"
    assert execution.requests


@pytest.mark.asyncio
async def test_walkforward_records_same_pair_strategy_that_was_not_selected():
    service, _, _, execution, _ = make_service()

    async def research_two_strategies(
        pair, *, limit, now_ms, fee_bps_per_side=None,
        fee_source="configured_assumption", preloaded_frames=None, preloaded_articles=None,
    ):
        return SimpleNamespace(
            news_guard=SimpleNamespace(state="clear"),
            candidates=[
                SimpleNamespace(
                    strategy="trend_pullback",
                    state="research_candidate",
                    rejection_reasons=[],
                ),
                SimpleNamespace(
                    strategy="dip_buying",
                    state="research_candidate",
                    rejection_reasons=[],
                ),
            ],
        )

    service.strategy_research_service.research = research_two_strategies

    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assert result.selected_pair == "btc_jpy"
    assert result.selected_strategy == "trend_pullback"
    assert len(execution.requests) == 1
    assert len(result.shadow_candidates) == 1
    alternative = result.shadow_candidates[0]
    assert alternative["pair"] == "btc_jpy"
    assert alternative["strategy"] == "dip_buying"
    assert alternative["blocked_stage"] == "walk_forward"
    assert alternative["rejection_reasons"] == [
        "walk_forward_selected_another_strategy_for_same_pair"
    ]


@pytest.mark.asyncio
async def test_snapshot_candle_read_retries_transient_supavisor_checkout(monkeypatch, caplog):
    service, gemini, selection, execution, market = make_service()
    original_load_frames = service.backtest_service.load_frames
    attempts = []
    delays = []

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr("sanny_crypto.paper.autonomy.asyncio.sleep", fake_sleep)

    async def flaky_load_frames(pair, *, limit, now_ms):
        attempts.append(pair)
        if len(attempts) < 3:
            from sqlalchemy.exc import OperationalError
            raise OperationalError(None, None, Exception("ECHECKOUTTIMEOUT"))
        return await original_load_frames(pair, limit=limit, now_ms=now_ms)

    service.backtest_service.load_frames = flaky_load_frames
    with caplog.at_level("WARNING"):
        result = await service.run_cycle(now_ms=NOW)

    assert result.state == "filled"
    assert attempts == ["btc_jpy", "btc_jpy", "btc_jpy"]
    assert delays == [1.0, 2.0]
    assert len(gemini.calls) == 1
    assert execution.requests


@pytest.mark.asyncio
async def test_snapshot_candle_read_does_not_retry_non_checkout_database_error(monkeypatch):
    service, gemini, selection, execution, market = make_service()
    delays = []

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr("sanny_crypto.paper.autonomy.asyncio.sleep", fake_sleep)

    async def failing_load_frames(pair, *, limit, now_ms):
        from sqlalchemy.exc import OperationalError
        raise OperationalError(None, None, Exception("permission denied"))

    service.backtest_service.load_frames = failing_load_frames
    result = await service.run_cycle(now_ms=NOW)

    assert result.state == "no_trade"
    assert result.rejection_reasons == [
        "market_snapshot_build_failed:btc_jpy:OperationalError"
    ]
    assert delays == []
    assert gemini.calls == []
    assert selection.calls == []
    assert execution.requests == []

@pytest.mark.asyncio
async def test_gemini_snapshot_uses_first_50_rows_from_shared_200_article_snapshot():
    service, _, _, _, market = make_service()
    ticker = (await market.get_tickers())[0]
    frames = await service._load_snapshot_frames("btc_jpy", now_ms=NOW)
    articles = [
        SimpleNamespace(
            asset_symbols=["ETH"],
            event_category="price_action",
            source_name="source",
            title=f"unrelated-{index}",
            summary="",
            published_at_ms=NOW - index,
            fetched_at_ms=NOW,
            impact="low",
            sentiment="neutral",
        )
        for index in range(50)
    ]
    articles.append(SimpleNamespace(
        asset_symbols=["BTC"],
        event_category="security_incident",
        source_name="source",
        title="article-51",
        summary="",
        published_at_ms=NOW,
        fetched_at_ms=NOW,
        impact="critical",
        sentiment="negative",
    ))

    snapshot = await service._build_market_snapshot(
        "btc_jpy",
        ticker,
        now_ms=NOW,
        frames=frames,
        articles=articles,
    )

    assert snapshot["recent_news"] == []
    assert service.strategy_research_service.news_repository.calls == []
