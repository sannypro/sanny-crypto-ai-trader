"""Bounded RSS 2.0 and Atom feed retrieval and parsing."""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

import httpx

from sanny_crypto.news.classifier import clean_text, parse_datetime_ms


@dataclass(frozen=True)
class FeedEntry:
    title: str
    summary: str
    url: str
    published_at_ms: int | None


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(element: ET.Element, names: set[str]) -> str | None:
    for child in element.iter():
        if child is not element and _local_name(child.tag) in names and child.text:
            return child.text.strip()
    return None


def canonicalize_url(value: str) -> str | None:
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return None
    if parts.scheme.lower() != "https" or not parts.netloc or parts.username or parts.password:
        return None
    query = [
        (key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
        if not key.lower().startswith("utm_")
        and key.lower() not in {"fbclid", "gclid", "mc_cid", "mc_eid"}
    ]
    return urlunsplit(("https", parts.netloc.lower(), parts.path or "/", urlencode(query), ""))


def parse_feed(content: bytes, *, max_items: int = 40, max_bytes: int = 1_000_000) -> list[FeedEntry]:
    if len(content) > max_bytes:
        raise ValueError("Feed exceeds the configured size limit.")
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ValueError("Feed is not valid XML.") from exc
    entries = [element for element in root.iter() if _local_name(element.tag) in {"item", "entry"}]
    results: list[FeedEntry] = []
    for entry in entries[:max_items]:
        title = clean_text(_child_text(entry, {"title"}), limit=500)
        summary = clean_text(_child_text(entry, {"description", "summary", "content", "encoded"}), limit=5000)
        link = None
        for child in entry:
            if _local_name(child.tag) == "link":
                candidate = child.attrib.get("href") or child.text
                if child.attrib.get("rel") not in (None, "alternate"):
                    continue
                if candidate:
                    link = candidate
                    break
        if not link:
            link = _child_text(entry, {"guid", "id"})
        canonical = canonicalize_url(link or "")
        published = _child_text(entry, {"pubdate", "published", "updated", "date"})
        if title and canonical:
            results.append(FeedEntry(title, summary, canonical, parse_datetime_ms(published)))
    return results


class NewsFeedClient:
    def __init__(self, *, timeout_seconds: float = 8.0, max_feed_bytes: int = 1_000_000) -> None:
        self.max_feed_bytes = max_feed_bytes
        self._client = httpx.AsyncClient(
            timeout=timeout_seconds, follow_redirects=True,
            headers={"User-Agent": "SannyCryptoAITrader/0.6"},
        )

    async def fetch(self, url: str) -> bytes:
        canonical = canonicalize_url(url)
        if canonical is None:
            raise ValueError("Only HTTPS feed URLs without embedded credentials are permitted.")
        expected_host = urlsplit(canonical).hostname
        response = await self._client.get(canonical)
        response.raise_for_status()
        final_parts = urlsplit(str(response.url))
        if final_parts.scheme != "https" or final_parts.hostname != expected_host:
            raise ValueError("Feed redirects must remain on the original HTTPS host.")
        content_type = response.headers.get("content-type", "").lower()
        if content_type and not any(value in content_type for value in ("xml", "rss", "atom", "text/plain", "html")):
            raise ValueError("Feed returned an unsupported content type.")
        if len(response.content) > self.max_feed_bytes:
            raise ValueError("Feed exceeds the configured size limit.")
        return response.content

    async def aclose(self) -> None:
        await self._client.aclose()
