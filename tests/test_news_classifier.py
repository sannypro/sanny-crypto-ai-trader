from sanny_crypto.news.classifier import classify_event, duplicate_group_id, freshness_status, parse_datetime_ms


def test_security_headline_gets_high_impact_and_negative_sentiment():
    category, impact, sentiment, assets = classify_event(
        "Exploit drains $12M from Solana protocol", "The attacker used a bridge vulnerability."
    )
    assert category == "security_incident"
    assert impact == "high"
    assert sentiment == "negative"
    assert "SOL" in assets


def test_macro_headline_is_classified_without_inventing_asset():
    category, impact, sentiment, assets = classify_event(
        "Federal Reserve rate decision moves crypto markets", "Inflation remains sticky."
    )
    assert category == "macro"
    assert impact == "medium"
    assert sentiment == "neutral"
    assert assets == []


def test_listing_and_delisting_are_distinct():
    assert classify_event("Exchange lists XRP", "")[0] == "listing"
    assert classify_event("Exchange delists XRP", "")[0] == "delisting"


def test_duplicate_group_ignores_common_stopwords():
    assert duplicate_group_id("Bitcoin rallies after the Fed decision") == duplicate_group_id(
        "The Bitcoin rallies after Fed decision"
    )


def test_freshness_requires_valid_publication_time():
    now = 1_800_000_000_000
    assert freshness_status(None, now_ms=now) == "unknown"
    assert freshness_status(now - 30 * 60 * 1000, now_ms=now) == "fresh"
    assert freshness_status(now - 8 * 60 * 60 * 1000, now_ms=now) == "stale"
    assert freshness_status(now + 20 * 60 * 1000, now_ms=now) == "future_dated"


def test_rss_and_atom_dates_parse_to_epoch_ms():
    assert parse_datetime_ms("Wed, 02 Oct 2002 13:00:00 GMT") == 1033563600000
    assert parse_datetime_ms("2026-12-03T12:00:00Z") is not None
