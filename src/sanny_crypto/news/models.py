"""Validated news, source provenance, and event-risk contracts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

EventCategory = Literal["security_incident", "exchange_outage", "regulatory", "macro", "listing", "delisting", "token_unlock", "protocol_upgrade", "market_structure", "other"]
ImpactLevel = Literal["critical", "high", "medium", "low", "unclassified"]
SentimentLabel = Literal["positive", "negative", "mixed", "neutral"]
FreshnessStatus = Literal["fresh", "recent", "stale", "unknown", "future_dated"]


class NewsSource(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(pattern=r"^[a-z0-9_-]{2,40}$")
    name: str = Field(min_length=1, max_length=80)
    feed_url: HttpUrl
    provenance: Literal["configured_feed"] = "configured_feed"


class NewsArticle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    article_id: str = Field(min_length=64, max_length=64)
    duplicate_group_id: str = Field(min_length=64, max_length=64)
    source_id: str
    source_name: str
    source_provenance: Literal["configured_feed"] = "configured_feed"
    title: str = Field(min_length=1, max_length=500)
    summary: str = Field(default="", max_length=5000)
    url: HttpUrl
    published_at_ms: int | None = Field(default=None, ge=0)
    first_seen_at_ms: int = Field(ge=0)
    fetched_at_ms: int = Field(ge=0)
    event_category: EventCategory = "other"
    impact: ImpactLevel = "unclassified"
    sentiment: SentimentLabel = "neutral"
    asset_symbols: list[str] = Field(default_factory=list, max_length=30)
    freshness: FreshnessStatus = "unknown"
    classification_method: Literal["deterministic_rules"] = "deterministic_rules"


class NewsSourceStatus(BaseModel):
    source_id: str
    source_name: str
    ok: bool
    fetched_count: int = 0
    inserted_count: int = 0
    duplicate_count: int = 0
    error: str | None = None
    fetched_at_ms: int


class NewsIngestResponse(BaseModel):
    started_at_ms: int
    completed_at_ms: int
    sources: list[NewsSourceStatus]
    fetched_count: int
    inserted_count: int
    duplicate_count: int
    failed_source_count: int
    note: str = ("News is unverified information. Deterministic labels are triage metadata, not confirmed facts, price forecasts, or trade instructions.")
