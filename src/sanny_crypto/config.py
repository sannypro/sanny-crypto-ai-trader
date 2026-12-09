"""Centralized application settings with safe trading defaults."""
from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")
    app_name: str = "Sanny Crypto AI Trader"
    app_env: Literal["development", "test", "production"] = "development"
    api_prefix: str = "/api/v1"
    trading_mode: Literal["paper", "live"] = "paper"
    paper_initial_cash_jpy: Decimal = Field(default=Decimal("100000"), gt=0, le=Decimal("1000000000"))
    paper_trailing_stop_bps: Decimal = Field(default=Decimal("100"), ge=0, le=2000)
    paper_position_scheduler_enabled: bool = True
    paper_position_scheduler_autostart: bool = True
    paper_position_scheduler_interval_seconds: int = Field(default=15, ge=5, le=300)
    paper_position_scheduler_lease_seconds: int = Field(default=180, ge=30, le=1800)
    paper_auto_entry_enabled: bool = True
    paper_auto_entry_interval_seconds: int = Field(default=3600, ge=600, le=86400)
    paper_auto_entry_max_pairs: int = Field(default=200, ge=1, le=200)
    paper_auto_entry_candle_limit: int = Field(default=12000, ge=9600, le=12000)
    live_trading_enabled: bool = False
    exchange_id: str = "bitbank"
    quote_currency: str = "JPY"
    default_timezone: str = "Asia/Tokyo"
    log_level: str = "INFO"
    max_daily_loss_pct: float = Field(default=2.0, gt=0, le=10)
    bitbank_public_base_url: str = "https://public.bitbank.cc"
    bitbank_catalog_base_url: str = "https://api.bitbank.cc/v1"
    bitbank_api_key: SecretStr | None = None
    bitbank_api_secret: SecretStr | None = None
    bitbank_stream_url: str = "https://stream.bitbank.cc"
    bitbank_request_timeout_seconds: float = Field(default=8.0, gt=0, le=60)
    bitbank_max_retries: int = Field(default=2, ge=0, le=5)
    database_url: str = "sqlite+aiosqlite:///./sanny_crypto_market.db"
    r2_archive_enabled: bool = False
    r2_account_id: str | None = None
    r2_access_key_id: SecretStr | None = None
    r2_secret_access_key: SecretStr | None = None
    r2_bucket_name: str | None = None
    r2_endpoint_url: str | None = None
    r2_prefix: str = Field(default="market-events/v1", max_length=240)
    r2_export_page_size: int = Field(default=500, ge=1, le=1000)
    r2_export_statement_timeout_ms: int = Field(default=15000, ge=1000, le=120000)
    market_data_stream_enabled: bool = False
    market_data_pairs: str = "btc_jpy,eth_jpy,xrp_jpy"
    market_data_candle_refresh_enabled: bool = False
    market_data_candle_refresh_interval_seconds: int = Field(default=60, ge=30, le=600)
    market_data_candle_refresh_lookback_seconds: int = Field(default=14400, ge=3600, le=86400)
    market_data_candle_refresh_pair_concurrency: int = Field(default=2, ge=1, le=4)
    market_data_backfill_readiness_concurrency: int = Field(default=1, ge=1, le=4)
    market_data_api_readiness_concurrency: int = Field(default=1, ge=1, le=4)
    backfill_admin_token: SecretStr | None = None
    backfill_github_actions_mode: bool = False
    paper_dashboard_token: SecretStr | None = None
    paper_dashboard_setup_token: SecretStr | None = None
    news_feeds: str = (
        "cointelegraph=https://cointelegraph.com/rss;"
        "coindesk=https://www.coindesk.com/arc/outboundfeeds/rss/;"
        "theblock=https://www.theblock.co/rss.xml"
    )
    news_request_timeout_seconds: float = Field(default=8.0, gt=0, le=30)
    news_max_feed_bytes: int = Field(default=1_000_000, ge=1024, le=1_000_000)
    news_max_items_per_feed: int = Field(default=40, ge=1, le=100)
    news_ingest_cooldown_seconds: int = Field(default=60, ge=0, le=3600)
    scanner_minimum_turnover_24h_jpy: Decimal = Field(default=Decimal("5000000"), gt=0)
    scanner_maximum_spread_bps: Decimal = Field(default=Decimal("30"), gt=0, le=500)
    scanner_maximum_ticker_age_seconds: int = Field(default=90, ge=5, le=3600)
    microstructure_maximum_book_age_seconds: int = Field(default=15, ge=1, le=120)
    microstructure_maximum_slippage_bps: Decimal = Field(default=Decimal("40"), gt=0, le=1000)
    microstructure_maximum_ticker_dislocation_bps: Decimal = Field(default=Decimal("50"), gt=0, le=1000)
    strategy_assumed_taker_fee_bps_per_side: Decimal = Field(default=Decimal("12"), ge=0, le=100)
    strategy_slippage_buffer_bps_per_side: Decimal = Field(default=Decimal("5"), ge=0, le=500)
    strategy_spread_cost_buffer_bps: Decimal = Field(default=Decimal("10"), ge=0, le=500)
    strategy_minimum_net_target_headroom_bps: Decimal = Field(default=Decimal("10"), ge=0, le=1000)
    strategy_minimum_reward_risk_ratio: Decimal = Field(default=Decimal("1.4"), gt=0, le=10)
    risk_per_trade_pct: Decimal = Field(default=Decimal("0.5"), gt=0, le=5)
    risk_maximum_position_pct: Decimal = Field(default=Decimal("20"), gt=0, le=100)
    risk_maximum_portfolio_exposure_pct: Decimal = Field(default=Decimal("50"), gt=0, le=100)
    risk_maximum_open_positions: int = Field(default=3, ge=1, le=50)
    risk_maximum_trades_per_day: int = Field(default=8, ge=1, le=500)
    risk_maximum_consecutive_losses: int = Field(default=3, ge=1, le=50)
    risk_loss_cooldown_seconds: int = Field(default=1800, ge=0, le=86400)
    risk_minimum_order_notional_jpy: Decimal = Field(default=Decimal("1000"), gt=0)
    risk_minimum_reward_risk_ratio: Decimal = Field(default=Decimal("1.4"), gt=0, le=10)
    risk_kill_switch_enabled: bool = False
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.8-flash"
    gemini_fallback_model: str | None = "gemini-3.5-flash-lite"
    groq_api_key: SecretStr | None = None
    groq_fallback_enabled: bool = False
    groq_gpt_oss_model: str = "openai/gpt-oss-120b"
    groq_qwen_model: str = "qwen/qwen3.8-27b"
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = "openrouter/free"
    ai_provider_timeout_seconds: float = Field(default=35.0, gt=0, le=90)

    @property
    def r2_effective_endpoint_url(self) -> str | None:
        if self.r2_endpoint_url and self.r2_endpoint_url.strip():
            return self.r2_endpoint_url.strip().rstrip("/")
        if self.r2_account_id and self.r2_account_id.strip():
            return f"https://{self.r2_account_id.strip()}.r2.cloudflarestorage.com"
        return None

    @model_validator(mode="after")
    def validate_r2_archive_configuration(self) -> "Settings":
        prefix = self.r2_prefix.strip("/")
        if prefix and any(part in {"", ".", ".."} for part in prefix.split("/")):
            raise ValueError("R2_PREFIX must contain safe, non-empty path segments.")
        if self.r2_archive_enabled:
            required = {
                "R2_ACCOUNT_ID": self.r2_account_id,
                "R2_ACCESS_KEY_ID": (
                    self.r2_access_key_id.get_secret_value()
                    if self.r2_access_key_id else ""
                ),
                "R2_SECRET_ACCESS_KEY": (
                    self.r2_secret_access_key.get_secret_value()
                    if self.r2_secret_access_key else ""
                ),
                "R2_BUCKET_NAME": self.r2_bucket_name,
                "R2_ENDPOINT_URL": self.r2_effective_endpoint_url,
            }
            missing = [name for name, value in required.items() if not value or not str(value).strip()]
            if missing:
                raise ValueError(
                    "R2 archive is enabled but required configuration is missing: "
                    + ", ".join(missing)
                )
        return self

    @model_validator(mode="after")
    def prevent_unapproved_live_mode(self) -> "Settings":
        if self.paper_position_scheduler_lease_seconds < 3 * self.paper_position_scheduler_interval_seconds:
            raise ValueError("PAPER_POSITION_SCHEDULER_LEASE_SECONDS must be at least three times its interval.")
        if self.trading_mode == "live" and not self.live_trading_enabled:
            raise ValueError("Live mode requires LIVE_TRADING_ENABLED=true; paper mode is the default.")
        if (
            self.paper_dashboard_setup_token is not None
            and self.paper_dashboard_setup_token.get_secret_value()
            and len(self.paper_dashboard_setup_token.get_secret_value()) < 32
        ):
            raise ValueError("PAPER_DASHBOARD_SETUP_TOKEN must contain at least 32 characters.")
        if (
            self.backfill_admin_token is not None
            and self.backfill_admin_token.get_secret_value()
            and len(self.backfill_admin_token.get_secret_value()) < 32
        ):
            raise ValueError("BACKFILL_ADMIN_TOKEN must contain at least 32 characters.")
        if self.risk_per_trade_pct > Decimal(str(self.max_daily_loss_pct)):
            raise ValueError("RISK_PER_TRADE_PCT cannot exceed MAX_DAILY_LOSS_PCT.")
        if self.risk_maximum_position_pct > self.risk_maximum_portfolio_exposure_pct:
            raise ValueError("RISK_MAXIMUM_POSITION_PCT cannot exceed total portfolio exposure.")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
