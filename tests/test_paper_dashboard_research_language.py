from pathlib import Path


def _dashboard_text():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def test_research_section_explains_hypothetical_results_in_plain_english():
    dashboard = _dashboard_text()

    for phrase in (
        "What Happened to Coins the Bot Didn't Buy?",
        "When the bot skips a coin",
        "if you had invested ¥10,000",
        "the dashboard estimates the gain or loss after 1, 4, and 24 hours",
        "These are hypothetical results",
        "They do not change your paper balance",
        "Why the Bot Skipped These Coins",
        "Would Have Gained After 24h",
        "Awaiting future price data",
        "Why skipped",
        "After 1h",
        "After 4h",
        "After 24h",
    ):
        assert phrase in dashboard


def test_research_section_translates_technical_stages_and_reasons():
    dashboard = _dashboard_text()

    for phrase in (
        "AI provider response",
        "AI market review",
        "Python strategy validation",
        "Strategy selection",
        "Final pre-trade safety check",
        "There is not enough historical candle data for this coin.",
        "The AI did not find favorable market conditions for a purchase.",
        "The portfolio's risk limits were not met.",
        "function shadowReasonText(raw)",
    ):
        assert phrase in dashboard

    assert "<th>Gate</th>" not in dashboard
    assert "rejected candidate" not in dashboard
    assert "24h win rate" not in dashboard
    assert "average_net_return_bps" in dashboard
    assert "Number(row.average_net_return_bps)/100" in dashboard


def test_research_results_remain_observation_only_and_keep_existing_data_sources():
    dashboard = _dashboard_text()

    assert 'request("shadow-trades?limit=100")' in dashboard
    assert 'request("scheduler/run-now"' in dashboard
    assert 'request("portfolio?limit=20")' in dashboard
    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
    assert "function renderShadowTrades(data)" in dashboard
    assert "function renderShadowAnalytics(analytics)" in dashboard
    assert "function shadowHorizonText(item,horizon)" in dashboard
