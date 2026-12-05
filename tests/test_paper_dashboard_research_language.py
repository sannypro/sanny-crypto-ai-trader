from pathlib import Path


def _dashboard_text():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def test_research_section_explains_hypothetical_results_in_plain_bengali():
    dashboard = _dashboard_text()

    for phrase in (
        "যে কয়েনগুলো Bot কেনেনি, পরে কী হয়েছিল?",
        "Bot যখন কেনার কথা ভেবেছিল",
        "¥10,000 দিয়ে কিনলে",
        "১, ৪ ও ২৪ ঘণ্টা পরে আনুমানিক কত লাভ বা ক্ষতি",
        "এগুলো আসল কেনাবেচা নয়",
        "এই হিসাব তোমার Paper balance",
        "Bot কেন কয়েন কেনেনি?",
        "২৪ ঘণ্টা পরে লাভ হতো",
        "এখনো পরের দামের অপেক্ষায়",
        "কেন কেনা হয়নি",
        "১ ঘণ্টা পরে",
        "৪ ঘণ্টা পরে",
        "২৪ ঘণ্টা পরে",
    ):
        assert phrase in dashboard


def test_research_section_translates_technical_stages_and_reasons():
    dashboard = _dashboard_text()

    for phrase in (
        "AI সেবা থেকে উত্তর পাওয়া",
        "AI দিয়ে বাজার যাচাই",
        "Bot-এর নিয়ম যাচাই",
        "ভালো কৌশল বেছে নেওয়া",
        "কেনার আগে শেষ নিরাপত্তা পরীক্ষা",
        "এই কয়েনের আগের দামের তথ্য যথেষ্ট পাওয়া যায়নি।",
        "AI-এর মতে তখন কেনার মতো ভালো বাজার পরিস্থিতি ছিল না।",
        "Bot-এর নির্ধারিত ঝুঁকির সীমা মেলেনি।",
        "function shadowReasonText(raw)",
    ):
        assert phrase in dashboard

    assert "<th>Gate</th>" not in dashboard
    assert "rejected candidate" not in dashboard
    assert "২৪h win rate" not in dashboard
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
