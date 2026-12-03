"""Conservative deterministic headline triage; not a truth or direction oracle."""

import hashlib
import re
import time
from datetime import UTC, datetime
from html import unescape

from sanny_crypto.news.models import EventCategory, FreshnessStatus, ImpactLevel, SentimentLabel

_CATEGORY_RULES: tuple[tuple[EventCategory, tuple[str, ...]], ...] = (
    ("security_incident", ("exploit", "hack", "hacked", "breach", "stolen", "drained", "vulnerability", "attack")),
    ("exchange_outage", ("exchange outage", "withdrawals suspended", "trading halted", "service disruption", "exchange insolvency", "bankruptcy")),
    ("regulatory", ("regulator", "regulatory", "sec ", "cftc", "lawsuit", "court ruling", "ban crypto", "license revoked")),
    ("macro", ("federal reserve", " fomc", "interest rate", "rate decision", "inflation", " cpi", "payrolls", "central bank", "treasury yield")),
    ("delisting", ("delisted", "delists", "delisting", "remove trading")),
    ("listing", ("lists ", "listed on", "listing", "to list")),
    ("token_unlock", ("token unlock", "unlocks", "vesting", "vested tokens")),
    ("protocol_upgrade", ("hard fork", "mainnet upgrade", "network upgrade", "protocol upgrade")),
    ("market_structure", ("liquidation", "liquidations", "etf inflow", "etf outflow", "market maker", "whale")),
)
_HIGH_IMPACT = ("exploit", "hack", "breach", "stolen", "drained", "withdrawals suspended", "trading halted", "insolvency", "bankruptcy", "network halted", "chain halted")
_MEDIUM_IMPACT = ("regulator", "regulatory", "lawsuit", "court ruling", "delist", "token unlock", "liquidation", "federal reserve", " fomc", "interest rate", "inflation", " cpi", "central bank", "hard fork", "mainnet upgrade", "listing")
_POSITIVE = ("approved", "approval", "wins", "surges", "rallies", "record high", "integrates", "launches", "funding secured", "inflow")
_NEGATIVE = ("hack", "exploit", "breach", "stolen", "drained", "ban", "lawsuit", "sued", "halts", "suspended", "outage", "bankruptcy", "insolvency", "crash", "plunges", "outflow")
_ASSET_ALIASES: dict[str, tuple[str, ...]] = {
    "BTC": ("bitcoin", "$btc", "btc"), "ETH": ("ethereum", "ether", "$eth", "eth"),
    "XRP": ("xrp", "$xrp"), "SOL": ("solana", "$sol", "sol"), "ADA": ("cardano", "$ada", "ada"),
    "DOGE": ("dogecoin", "$doge", "doge"), "BNB": ("bnb", "$bnb", "binance coin"),
    "DOT": ("polkadot", "$dot"), "LINK": ("chainlink", "$link"), "LTC": ("litecoin", "$ltc"),
    "AVAX": ("avalanche", "$avax"), "BCH": ("bitcoin cash", "$bch"), "MATIC": ("polygon", "$matic", "matic"),
}
_STOPWORDS = {"a", "an", "and", "as", "at", "by", "for", "from", "in", "into", "is", "of", "on", "or", "the", "to", "with", "after", "before", "amid"}


def clean_text(value: str | None, *, limit: int = 5000) -> str:
    text = unescape(value or "")
    text = re.sub(r"(?is)<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def normalize_title(title: str) -> str:
    words = re.findall(r"[a-z0-9]+", clean_text(title, limit=1000).lower())
    return " ".join(word for word in words if word not in _STOPWORDS)


def duplicate_group_id(title: str) -> str:
    return hashlib.sha256(normalize_title(title).encode("utf-8")).hexdigest()


def classify_event(title: str, summary: str = "") -> tuple[EventCategory, ImpactLevel, SentimentLabel, list[str]]:
    text = f" {clean_text(title).lower()} {clean_text(summary).lower()} "
    category: EventCategory = "other"
    for candidate, terms in _CATEGORY_RULES:
        if any(term in text for term in terms):
            category = candidate
            break
    if any(term in text for term in _HIGH_IMPACT):
        impact: ImpactLevel = "high"
    elif any(term in text for term in _MEDIUM_IMPACT):
        impact = "medium"
    else:
        impact = "low"
    positive = sum(term in text for term in _POSITIVE)
    negative = sum(term in text for term in _NEGATIVE)
    if positive and negative:
        sentiment: SentimentLabel = "mixed"
    elif positive > negative:
        sentiment = "positive"
    elif negative > positive:
        sentiment = "negative"
    else:
        sentiment = "neutral"
    assets = [symbol for symbol, aliases in _ASSET_ALIASES.items() if any(
        re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", text) for alias in aliases
    )]
    return category, impact, sentiment, assets


def freshness_status(published_at_ms: int | None, *, now_ms: int | None = None) -> FreshnessStatus:
    if published_at_ms is None:
        return "unknown"
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    age_ms = now - published_at_ms
    if age_ms < -5 * 60 * 1000:
        return "future_dated"
    if age_ms <= 60 * 60 * 1000:
        return "fresh"
    if age_ms <= 6 * 60 * 60 * 1000:
        return "recent"
    return "stale"


def parse_datetime_ms(value: str | None) -> int | None:
    if not value:
        return None
    from email.utils import parsedate_to_datetime
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value.strip())
        except (TypeError, ValueError, OverflowError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp() * 1000)
