"""FastAPI application entry point and managed service lifecycle."""
import asyncio
import logging
import time
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

from fastapi.responses import FileResponse, HTMLResponse

from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError

from sanny_crypto.analysis.service import TechnicalAnalysisService
from sanny_crypto.api.analysis import router as analysis_router
from sanny_crypto.api.archive import router as archive_router
from sanny_crypto.api.backtest import router as backtest_router
from sanny_crypto.api.bitbank_account import router as bitbank_account_router
from sanny_crypto.api.health import router as health_router
from sanny_crypto.api.intelligence import router as intelligence_router
from sanny_crypto.api.market import router as market_router
from sanny_crypto.api.market_data import router as market_data_router
from sanny_crypto.api.microstructure import router as microstructure_router
from sanny_crypto.api.news import router as news_router
from sanny_crypto.api.paper import router as paper_router
from sanny_crypto.api.risk import router as risk_router
from sanny_crypto.api.scanner import router as scanner_router
from sanny_crypto.api.selection import router as selection_router
from sanny_crypto.api.strategy import router as strategy_router
from sanny_crypto.backtest.engine import ShortTermBacktestEngine
from sanny_crypto.backtest.service import BacktestService
from sanny_crypto.config import get_settings
from sanny_crypto.exchange.bitbank.catalog import BitbankMarketCatalogClient
from sanny_crypto.exchange.bitbank.client import BitbankPublicClient
from sanny_crypto.exchange.bitbank.private_client import BitbankReadOnlyClient
from sanny_crypto.intelligence.gemini import GeminiMarketInterpreter
from sanny_crypto.intelligence.multi_provider import MultiProviderMarketInterpreter
from sanny_crypto.intelligence.service import MarketIntelligenceService
from sanny_crypto.market_data.processor import MarketDataProcessor
from sanny_crypto.market_data.candle_refresh import run_candle_refresh_worker
from sanny_crypto.market_data.backfill_worker import HistoricalBackfillWorker
from sanny_crypto.market_data.storage import SQLAlchemyMarketEventRepository
from sanny_crypto.market_data.stream_worker import BitbankStreamIngestor
from sanny_crypto.microstructure.engine import OrderBookMicrostructureEngine
from sanny_crypto.news.feeds import NewsFeedClient
from sanny_crypto.news.service import NewsIntelligenceService, parse_sources
from sanny_crypto.news.storage import SQLAlchemyNewsRepository
from sanny_crypto.paper.storage import SQLAlchemyPaperLedgerRepository
from sanny_crypto.paper.execution import PaperExecutionSimulator
from sanny_crypto.paper.service import PaperExecutionService
from sanny_crypto.paper.manager import PaperPositionManager
from sanny_crypto.paper.autonomy import PaperAutoEntryService
from sanny_crypto.paper.performance import PaperPerformanceService
from sanny_crypto.paper.shadow import PaperShadowTradeTracker
from sanny_crypto.paper.scheduler import PaperPositionScheduler
from sanny_crypto.risk.engine import PortfolioRiskEngine
from sanny_crypto.selection.engine import WalkForwardSelectionEngine
from sanny_crypto.selection.service import WalkForwardSelectionService
from sanny_crypto.scanner.engine import MarketScannerEngine
from sanny_crypto.strategy.engine import StrategyResearchEngine
from sanny_crypto.strategy.service import StrategyResearchService
from sanny_crypto.telemetry import DashboardRefreshTelemetryMiddleware


LOGGER = logging.getLogger("uvicorn.error")


STARTUP_DB_RETRY_ATTEMPTS = 3
STARTUP_DB_RETRY_BASE_DELAY_SECONDS = 1.0


async def _run_bitbank_stream_worker(worker: BitbankStreamIngestor, pairs: list[str]) -> None:
    # Use the same configured Uvicorn logger as lifespan diagnostics so worker
    # startup is visible even when package logger routing differs in production.
    LOGGER.info("Bitbank public stream worker coroutine entered: pairs=%d", len(pairs))
    await worker.run(pairs)


def _log_stream_task_result(task: asyncio.Task) -> None:
    if task.cancelled():
        LOGGER.info("Bitbank public stream background task cancelled")
        return
    error = task.exception()
    if error is not None:
        LOGGER.error(
            "Bitbank public stream background task exited with an unhandled error",
            exc_info=(type(error), error, error.__traceback__),
        )
    else:
        LOGGER.warning("Bitbank public stream background task exited unexpectedly")


async def _initialize_repository_with_retry(label: str, initialize) -> None:
    """Retry only transient Supavisor transaction-pool checkout timeouts."""
    for attempt in range(1, STARTUP_DB_RETRY_ATTEMPTS + 1):
        try:
            await initialize()
            return
        except SQLAlchemyError as exc:
            message = str(exc).lower()
            transient_checkout_timeout = (
                "echeckouttimeout" in message
                or "unable to check out connection" in message
            )
            if not transient_checkout_timeout or attempt >= STARTUP_DB_RETRY_ATTEMPTS:
                raise
            delay = STARTUP_DB_RETRY_BASE_DELAY_SECONDS * (2 ** (attempt - 1))
            LOGGER.warning(
                "Database startup checkout timed out; retrying repository initialization "
                "(repository=%s attempt=%d/%d delay_seconds=%.1f)",
                label, attempt, STARTUP_DB_RETRY_ATTEMPTS, delay,
            )
            await asyncio.sleep(delay)


def _historical_backfill_worker_mode(settings, *, paper_scheduler_enabled: bool) -> tuple[bool, bool]:
    """Return (initialize_worker, start_background_loop) without coupling signed triggers to refresh."""
    background_enabled = (
        paper_scheduler_enabled
        and settings.paper_position_scheduler_autostart
        and settings.market_data_candle_refresh_enabled
    )
    admin_token_configured = bool(
        settings.backfill_admin_token
        and settings.backfill_admin_token.get_secret_value()
    )
    on_demand_trigger_enabled = (
        settings.backfill_github_actions_mode or admin_token_configured
    )
    initialize_worker = background_enabled or on_demand_trigger_enabled
    start_background_loop = background_enabled and not settings.backfill_github_actions_mode
    return initialize_worker, start_background_loop


@asynccontextmanager
async def lifespan(application: FastAPI):
    settings = get_settings()
    client = BitbankPublicClient(settings=settings)
    bitbank_private_client = None
    if settings.bitbank_api_key and settings.bitbank_api_secret:
        api_key = settings.bitbank_api_key.get_secret_value()
        api_secret = settings.bitbank_api_secret.get_secret_value()
        if api_key and api_secret:
            bitbank_private_client = BitbankReadOnlyClient(api_key, api_secret)
    catalog_client = BitbankMarketCatalogClient(
        base_url=settings.bitbank_catalog_base_url,
        timeout_seconds=settings.bitbank_request_timeout_seconds,
    )
    repository = SQLAlchemyMarketEventRepository(settings.database_url)
    # Share one SQLAlchemy engine/pool across all repositories using the same
    # Supabase database. Separate pools multiply connections against the
    # project-wide Supavisor session limit.
    news_repository = SQLAlchemyNewsRepository(
        settings.database_url, engine=repository.engine
    )
    news_client = NewsFeedClient(
        timeout_seconds=settings.news_request_timeout_seconds,
        max_feed_bytes=settings.news_max_feed_bytes,
    )
    await _initialize_repository_with_retry("market_events", repository.initialize)
    await _initialize_repository_with_retry("news_articles", news_repository.initialize)
    paper_repository = SQLAlchemyPaperLedgerRepository(settings.database_url, engine=repository.engine)
    await _initialize_repository_with_retry(
        "paper_ledger",
        lambda: paper_repository.initialize(
            initial_cash_jpy=settings.paper_initial_cash_jpy,
            quote_currency=settings.quote_currency,
            now_ms=int(time.time() * 1000),
        ),
    )
    processor = MarketDataProcessor(repository)
    application.state.settings = settings
    application.state.bitbank_public_client = client
    application.state.bitbank_private_client = bitbank_private_client
    application.state.bitbank_catalog_client = catalog_client
    application.state.market_event_repository = repository
    application.state.paper_ledger_repository = paper_repository
    application.state.paper_execution_simulator = PaperExecutionSimulator(
        maximum_book_age_seconds=settings.microstructure_maximum_book_age_seconds,
        maximum_slippage_bps=settings.microstructure_maximum_slippage_bps,
    )
    application.state.market_data_processor = processor
    application.state.technical_analysis_service = TechnicalAnalysisService(repository)
    application.state.market_intelligence_service = MarketIntelligenceService(repository)
    gemini_interpreter = GeminiMarketInterpreter(
        settings.gemini_api_key,
        model=settings.gemini_model,
        fallback_model=settings.gemini_fallback_model,
    )
    application.state.gemini_market_interpreter = MultiProviderMarketInterpreter(
        gemini_interpreter=gemini_interpreter,
        groq_api_key=settings.groq_api_key,
        groq_fallback_enabled=settings.groq_fallback_enabled,
        openrouter_api_key=settings.openrouter_api_key,
        groq_gpt_oss_model=settings.groq_gpt_oss_model,
        groq_qwen_model=settings.groq_qwen_model,
        openrouter_model=settings.openrouter_model,
        timeout_seconds=settings.ai_provider_timeout_seconds,
    )
    LOGGER.info(
        "AI provider readiness: gemini_key_configured=%s groq_key_configured=%s "
        "groq_fallback_enabled=%s openrouter_key_configured=%s "
        "openrouter_model=%s trading_mode=%s live_trading_enabled=%s",
        bool(settings.gemini_api_key and settings.gemini_api_key.get_secret_value()),
        bool(settings.groq_api_key and settings.groq_api_key.get_secret_value()),
        settings.groq_fallback_enabled,
        bool(settings.openrouter_api_key and settings.openrouter_api_key.get_secret_value()),
        settings.openrouter_model,
        settings.trading_mode,
        settings.live_trading_enabled,
    )
    application.state.news_repository = news_repository
    application.state.news_feed_client = news_client
    application.state.news_intelligence_service = NewsIntelligenceService(
        news_repository, news_client, parse_sources(settings.news_feeds),
        max_items_per_feed=settings.news_max_items_per_feed,
        max_feed_bytes=settings.news_max_feed_bytes,
        refresh_cooldown_seconds=settings.news_ingest_cooldown_seconds,
    )
    application.state.market_scanner_engine = MarketScannerEngine(
        minimum_turnover_24h_jpy=settings.scanner_minimum_turnover_24h_jpy,
        maximum_spread_bps=settings.scanner_maximum_spread_bps,
        maximum_ticker_age_seconds=settings.scanner_maximum_ticker_age_seconds,
    )
    application.state.order_book_microstructure_engine = OrderBookMicrostructureEngine(
        maximum_book_age_seconds=settings.microstructure_maximum_book_age_seconds,
        maximum_slippage_bps=settings.microstructure_maximum_slippage_bps,
        maximum_ticker_dislocation_bps=settings.microstructure_maximum_ticker_dislocation_bps,
    )
    strategy_engine = StrategyResearchEngine(
        assumed_taker_fee_bps_per_side=settings.strategy_assumed_taker_fee_bps_per_side,
        slippage_buffer_bps_per_side=settings.strategy_slippage_buffer_bps_per_side,
        spread_cost_buffer_bps=settings.strategy_spread_cost_buffer_bps,
        minimum_net_target_headroom_bps=settings.strategy_minimum_net_target_headroom_bps,
        minimum_reward_risk_ratio=settings.strategy_minimum_reward_risk_ratio,
    )
    application.state.strategy_assumed_taker_fee_bps_per_side = settings.strategy_assumed_taker_fee_bps_per_side
    application.state.strategy_research_service = StrategyResearchService(
        repository, news_repository, strategy_engine,
    )
    application.state.portfolio_risk_engine = PortfolioRiskEngine(
        risk_per_trade_pct=settings.risk_per_trade_pct,
        maximum_daily_loss_pct=Decimal(str(settings.max_daily_loss_pct)),
        maximum_position_pct=settings.risk_maximum_position_pct,
        maximum_portfolio_exposure_pct=settings.risk_maximum_portfolio_exposure_pct,
        maximum_open_positions=settings.risk_maximum_open_positions,
        maximum_trades_per_day=settings.risk_maximum_trades_per_day,
        maximum_consecutive_losses=settings.risk_maximum_consecutive_losses,
        loss_cooldown_seconds=settings.risk_loss_cooldown_seconds,
        minimum_order_notional_jpy=settings.risk_minimum_order_notional_jpy,
        minimum_reward_risk_ratio=settings.risk_minimum_reward_risk_ratio,
        assumed_taker_fee_bps_per_side=settings.strategy_assumed_taker_fee_bps_per_side,
        kill_switch_enabled=settings.risk_kill_switch_enabled,
    )

    application.state.paper_execution_service = PaperExecutionService(
        strategy_research_service=application.state.strategy_research_service,
        paper_ledger_repository=paper_repository,
        paper_execution_simulator=application.state.paper_execution_simulator,
        portfolio_risk_engine=application.state.portfolio_risk_engine,
        microstructure_engine=application.state.order_book_microstructure_engine,
        market_client=client,
        catalog_client=catalog_client,
        fallback_fee_bps_per_side=settings.strategy_assumed_taker_fee_bps_per_side,
        minimum_order_notional_jpy=settings.risk_minimum_order_notional_jpy,
        maximum_ticker_age_seconds=settings.scanner_maximum_ticker_age_seconds,
        quote_currency=settings.quote_currency,
        timezone_name=settings.default_timezone,
        trailing_stop_bps=settings.paper_trailing_stop_bps,
    )

    application.state.paper_position_manager = PaperPositionManager(
        paper_ledger_repository=paper_repository,
        market_client=client,
        catalog_client=catalog_client,
        paper_execution_simulator=application.state.paper_execution_simulator,
        microstructure_engine=application.state.order_book_microstructure_engine,
        fallback_fee_bps_per_side=settings.strategy_assumed_taker_fee_bps_per_side,
        minimum_order_notional_jpy=settings.risk_minimum_order_notional_jpy,
        maximum_ticker_age_seconds=settings.scanner_maximum_ticker_age_seconds,
        quote_currency=settings.quote_currency,
    )

    backtest_engine = ShortTermBacktestEngine(
        risk_per_trade_pct=settings.risk_per_trade_pct,
        maximum_daily_loss_pct=Decimal(str(settings.max_daily_loss_pct)),
        maximum_position_pct=settings.risk_maximum_position_pct,
        maximum_trades_per_day=settings.risk_maximum_trades_per_day,
        maximum_consecutive_losses=settings.risk_maximum_consecutive_losses,
        loss_cooldown_seconds=settings.risk_loss_cooldown_seconds,
    )
    application.state.backtest_service = BacktestService(repository, backtest_engine)
    application.state.walk_forward_selection_service = WalkForwardSelectionService(
        application.state.backtest_service,
        WalkForwardSelectionEngine(backtest_engine),
        fallback_taker_fee_bps_per_side=settings.strategy_assumed_taker_fee_bps_per_side,
        slippage_bps_per_side=settings.strategy_slippage_buffer_bps_per_side,
        spread_cost_buffer_bps=settings.strategy_spread_cost_buffer_bps,
        initial_capital_jpy=Decimal("100000"),
    )
    paper_auto_entry_enabled = (
        settings.paper_auto_entry_enabled
        and settings.trading_mode == "paper"
        and not settings.live_trading_enabled
    )
    application.state.paper_auto_entry_service = PaperAutoEntryService(
        catalog_client=catalog_client,
        market_client=client,
        scanner_engine=application.state.market_scanner_engine,
        selection_service=application.state.walk_forward_selection_service,
        paper_execution_service=application.state.paper_execution_service,
        gemini_interpreter=application.state.gemini_market_interpreter,
        backtest_service=application.state.backtest_service,
        strategy_research_service=application.state.strategy_research_service,
        # Refresh feeds from the long-running production service. The one-shot
        # GitHub runner performs its own explicit refresh before scheduler.run_once();
        # keeping development/test app startup offline avoids unexpected network I/O.
        news_intelligence_service=(
            application.state.news_intelligence_service
            if settings.app_env == "production"
            else None
        ),
        max_pairs=settings.paper_auto_entry_max_pairs,
        candle_limit=settings.paper_auto_entry_candle_limit,
        entry_interval_seconds=settings.paper_auto_entry_interval_seconds,
        enabled=paper_auto_entry_enabled,
        audit_repository=paper_repository,
        shadow_fee_bps_per_side=settings.strategy_assumed_taker_fee_bps_per_side,
        shadow_slippage_bps_per_side=settings.strategy_slippage_buffer_bps_per_side,
        shadow_spread_cost_bps=settings.strategy_spread_cost_buffer_bps,
    )
    application.state.paper_shadow_trade_tracker = PaperShadowTradeTracker(
        paper_ledger_repository=paper_repository,
        market_data_repository=repository,
    )
    application.state.paper_performance_service = PaperPerformanceService(
        paper_ledger_repository=paper_repository,
        market_client=client,
        maximum_ticker_age_seconds=settings.scanner_maximum_ticker_age_seconds,
        quote_currency=settings.quote_currency,
        timezone_name=settings.default_timezone,
    )

    paper_scheduler_enabled = (
        settings.paper_position_scheduler_enabled
        and settings.trading_mode == "paper"
        and not settings.live_trading_enabled
    )
    gemini_key_configured = bool(
        settings.gemini_api_key and settings.gemini_api_key.get_secret_value()
    )
    dashboard_token_configured = bool(
        settings.paper_dashboard_token and settings.paper_dashboard_token.get_secret_value()
    )
    LOGGER.info(
        "Startup preflight: database_backend=%s trading_mode=%s live_trading_enabled=%s "
        "gemini_api_key_configured=%s paper_dashboard_token_configured=%s "
        "paper_auto_entry_enabled=%s paper_position_scheduler_enabled=%s "
        "auto_entry_interval_seconds=%s position_scheduler_interval_seconds=%s "
        "position_scheduler_autostart=%s market_data_stream_enabled=%s "
        "market_data_candle_refresh_enabled=%s candle_refresh_lookback_seconds=%s "
        "candle_refresh_pair_concurrency=%s backfill_readiness_concurrency=%s",
        repository.engine.dialect.name,
        settings.trading_mode,
        settings.live_trading_enabled,
        gemini_key_configured,
        dashboard_token_configured,
        paper_auto_entry_enabled,
        paper_scheduler_enabled,
        settings.paper_auto_entry_interval_seconds,
        settings.paper_position_scheduler_interval_seconds,
        settings.paper_position_scheduler_autostart,
        settings.market_data_stream_enabled,
        settings.market_data_candle_refresh_enabled,
        settings.market_data_candle_refresh_lookback_seconds,
        settings.market_data_candle_refresh_pair_concurrency,
        settings.market_data_backfill_readiness_concurrency,
    )
    application.state.paper_position_scheduler = PaperPositionScheduler(
        paper_ledger_repository=paper_repository,
        paper_position_manager=application.state.paper_position_manager,
        interval_seconds=settings.paper_position_scheduler_interval_seconds,
        lease_seconds=settings.paper_position_scheduler_lease_seconds,
        enabled=paper_scheduler_enabled,
        paper_auto_entry_service=(
            application.state.paper_auto_entry_service if paper_auto_entry_enabled else None
        ),
        paper_shadow_trade_tracker=application.state.paper_shadow_trade_tracker,
        auto_entry_interval_seconds=settings.paper_auto_entry_interval_seconds,
    )
    scheduler_stop_event = asyncio.Event()
    scheduler_task = None
    if paper_scheduler_enabled and settings.paper_position_scheduler_autostart:
        scheduler_task = asyncio.create_task(
            application.state.paper_position_scheduler.run_forever(scheduler_stop_event),
            name="paper-position-management-scheduler",
        )
    stream_task = None
    if settings.market_data_stream_enabled:
        worker = BitbankStreamIngestor(settings, processor)
        pairs = [pair.strip() for pair in settings.market_data_pairs.split(",") if pair.strip()]
        application.state.bitbank_stream_worker = worker
        stream_task = asyncio.create_task(
            _run_bitbank_stream_worker(worker, pairs), name="bitbank-public-market-stream"
        )
        stream_task.add_done_callback(_log_stream_task_result)
        LOGGER.info(
            "Bitbank public stream background task scheduled: task_name=%s pairs=%d",
            stream_task.get_name(),
            len(pairs),
        )
    else:
        LOGGER.info("Bitbank public stream disabled by configuration")
        application.state.bitbank_stream_worker = None
    candle_refresh_stop_event = asyncio.Event()
    candle_refresh_task = None
    if settings.market_data_candle_refresh_enabled:
        configured_refresh_pairs = [
            pair.strip().lower()
            for pair in settings.market_data_pairs.split(",")
            if pair.strip()
        ]
        # Keep the recurring REST writer deliberately limited to the explicitly
        # configured pairs. Loading the entire exchange catalogue here can turn
        # a small refresh job into hundreds of requests and database writes,
        # which is unsafe on the single-instance service and small Supabase pool.
        refresh_pairs = list(dict.fromkeys(configured_refresh_pairs))
        if not refresh_pairs:
            raise RuntimeError("No configured pairs are available for candle refresh.")
        LOGGER.info(
            "Candle refresh universe restricted to configured pairs: quote=%s pairs=%d",
            settings.quote_currency.upper(),
            len(refresh_pairs),
        )
        candle_refresh_task = asyncio.create_task(
            run_candle_refresh_worker(
                client,
                processor,
                refresh_pairs,
                stop_event=candle_refresh_stop_event,
                interval_seconds=settings.market_data_candle_refresh_interval_seconds,
                lookback_seconds=settings.market_data_candle_refresh_lookback_seconds,
                priority_pairs=refresh_pairs,
                pair_concurrency=settings.market_data_candle_refresh_pair_concurrency,
            ),
            name="bitbank-recent-candle-refresh",
        )
    historical_backfill_stop_event = asyncio.Event()
    historical_backfill_task = None
    initialize_backfill_worker, start_backfill_background_loop = (
        _historical_backfill_worker_mode(
            settings, paper_scheduler_enabled=paper_scheduler_enabled
        )
    )
    if initialize_backfill_worker:
        historical_backfill_worker = HistoricalBackfillWorker(
            application=application,
            interval_seconds=300,
            initial_delay_seconds=60,
            max_tasks_per_cycle=12,
            candidate_limit=200,
            readiness_concurrency=settings.market_data_backfill_readiness_concurrency,
        )
        application.state.market_data_backfill_worker = historical_backfill_worker
        if settings.backfill_github_actions_mode:
            LOGGER.info(
                "Historical candle backfill worker initialized for verified GitHub Actions "
                "triggers; local background loop disabled"
            )
        elif start_backfill_background_loop:
            historical_backfill_task = asyncio.create_task(
                historical_backfill_worker.run_forever(historical_backfill_stop_event),
                name="bitbank-historical-candle-backfill",
            )
            LOGGER.info(
                "Historical candle backfill worker started "
                "(interval=300s initial_delay=60s max_tasks_per_cycle=12)"
            )
        else:
            LOGGER.info(
                "Historical candle backfill worker initialized for signed on-demand triggers; "
                "background loop disabled"
            )
    application.state.market_data_backfill_cycle_task = None
    application.state.market_data_backfill_cycle_status = {"status": "idle"}
    try:
        yield
    finally:
        backfill_cycle_task = getattr(
            application.state, "market_data_backfill_cycle_task", None
        )
        if backfill_cycle_task is not None and not backfill_cycle_task.done():
            backfill_cycle_task.cancel()
            try:
                await backfill_cycle_task
            except asyncio.CancelledError:
                pass
        if historical_backfill_task is not None:
            historical_backfill_stop_event.set()
            if not historical_backfill_task.done():
                historical_backfill_task.cancel()
            try:
                await historical_backfill_task
            except asyncio.CancelledError:
                pass
        if candle_refresh_task is not None:
            candle_refresh_stop_event.set()
            if not candle_refresh_task.done():
                candle_refresh_task.cancel()
            try:
                await candle_refresh_task
            except asyncio.CancelledError:
                pass
        scheduler_stop_event.set()
        await application.state.paper_position_scheduler.shutdown()
        if scheduler_task is not None:
            await scheduler_task
        if stream_task is not None:
            stream_task.cancel()
            try:
                await stream_task
            except asyncio.CancelledError:
                pass
        await news_client.aclose()
        if bitbank_private_client is not None:
            await bitbank_private_client.aclose()
        await catalog_client.aclose()
        await client.aclose()
        await paper_repository.close()
        await news_repository.close()
        await repository.close()


settings = get_settings()
app = FastAPI(title=settings.app_name, version="0.6.0", lifespan=lifespan)
app.add_middleware(DashboardRefreshTelemetryMiddleware, api_prefix=settings.api_prefix)

@app.get("/dashboard", include_in_schema=False)
def paper_dashboard():
    """Serve the paper trading dashboard with the terminal workspace theme."""
    static_dir = Path(__file__).parent / "static"
    dashboard_file = static_dir / "paper_dashboard.html"
    stylesheet = '<link rel="stylesheet" href="/dashboard-terminal.css?v=7"><link rel="stylesheet" href="/dashboard-tailwind.css?v=1">'
    html = dashboard_file.read_text(encoding="utf-8").replace("</head>", f"{stylesheet}</head>", 1)
    return HTMLResponse(content=html)


@app.get("/dashboard-terminal.css", include_in_schema=False)
def dashboard_terminal_stylesheet():
    """Serve the independently cached terminal dashboard stylesheet."""
    stylesheet = Path(__file__).parent / "static" / "dashboard_terminal.css"
    return FileResponse(stylesheet, media_type="text/css", headers={"Cache-Control": "public, max-age=3600"})

@app.get("/dashboard-tailwind.css", include_in_schema=False)
def dashboard_tailwind_stylesheet():
    """Serve the production-compiled Tailwind utility stylesheet."""
    stylesheet = Path(__file__).parent / "static" / "dashboard_tailwind.css"
    return FileResponse(stylesheet, media_type="text/css", headers={"Cache-Control": "public, max-age=3600"})
app.include_router(health_router, prefix=settings.api_prefix)
app.include_router(archive_router, prefix=settings.api_prefix)
app.include_router(bitbank_account_router, prefix=settings.api_prefix)
app.include_router(market_router, prefix=settings.api_prefix)
app.include_router(market_data_router, prefix=settings.api_prefix)
app.include_router(analysis_router, prefix=settings.api_prefix)
app.include_router(intelligence_router, prefix=settings.api_prefix)
app.include_router(news_router, prefix=settings.api_prefix)
app.include_router(paper_router, prefix=settings.api_prefix)
app.include_router(scanner_router, prefix=settings.api_prefix)
app.include_router(microstructure_router, prefix=settings.api_prefix)
app.include_router(strategy_router, prefix=settings.api_prefix)
app.include_router(risk_router, prefix=settings.api_prefix)
app.include_router(backtest_router, prefix=settings.api_prefix)
app.include_router(selection_router, prefix=settings.api_prefix)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": settings.app_name, "docs": "/docs",
        "health": f"{settings.api_prefix}/health",
        "market_data": f"{settings.api_prefix}/market/bitbank",
        "normalized_events": f"{settings.api_prefix}/market-data/events",
        "technical_analysis": f"{settings.api_prefix}/analysis/indicators",
        "market_intelligence": f"{settings.api_prefix}/intelligence/market",
        "gemini_interpretation": f"{settings.api_prefix}/intelligence/interpret",
        "news_articles": f"{settings.api_prefix}/news/articles",
        "news_ingest": f"{settings.api_prefix}/news/ingest",
        "market_scanner": f"{settings.api_prefix}/scanner/bitbank/jpy",
        "microstructure": f"{settings.api_prefix}/microstructure/bitbank/jpy",
        "strategy_research": f"{settings.api_prefix}/strategy/research/{{pair}}",
        "portfolio_risk": f"{settings.api_prefix}/risk/evaluate",
        "paper_portfolio": f"{settings.api_prefix}/paper/portfolio",
        "paper_execute": f"{settings.api_prefix}/paper/execute",
        "paper_manage": f"{settings.api_prefix}/paper/manage",
        "paper_scheduler": f"{settings.api_prefix}/paper/scheduler",
        "paper_performance": f"{settings.api_prefix}/paper/performance",
        "backtest_simulation": f"{settings.api_prefix}/backtest/run/{{pair}}",
        "walk_forward_selection": f"{settings.api_prefix}/selection/market-wide",
    }
