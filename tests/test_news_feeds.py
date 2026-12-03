import pytest

from sanny_crypto.news.feeds import canonicalize_url, parse_feed

RSS = b"""<?xml version='1.0'?><rss version='2.0'><channel><item><title>Bitcoin news &amp; markets</title><link>https://example.com/story?utm_source=rss&amp;id=7#top</link><pubDate>Wed, 02 Oct 2002 13:00:00 GMT</pubDate><description><![CDATA[<p>Bitcoin rises</p>]]></description></item></channel></rss>"""
ATOM = b"""<?xml version='1.0'?><feed xmlns='http://www.w3.org/2005/Atom'><entry><title>Ethereum upgrade</title><link href='https://example.com/eth' rel='alternate'/><published>2026-12-03T12:00:00Z</published><summary>Network upgrade</summary></entry></feed>"""


def test_parse_rss_item_and_strip_tracking_parameters():
    items = parse_feed(RSS)
    assert len(items) == 1
    assert items[0].title == "Bitcoin news & markets"
    assert items[0].url == "https://example.com/story?id=7"
    assert items[0].summary == "Bitcoin rises"
    assert items[0].published_at_ms == 1033563600000


def test_parse_atom_entry():
    items = parse_feed(ATOM)
    assert len(items) == 1
    assert items[0].title == "Ethereum upgrade"
    assert items[0].url == "https://example.com/eth"
    assert items[0].published_at_ms is not None


def test_reject_http_links_and_credentials():
    assert canonicalize_url("http://example.com/a") is None
    assert canonicalize_url("https://user:pass@example.com/a") is None


def test_invalid_xml_and_oversized_feed_are_rejected():
    with pytest.raises(ValueError, match="valid XML"):
        parse_feed(b"<rss>")
    with pytest.raises(ValueError, match="size limit"):
        parse_feed(b" " * 1_000_001)
