from pathlib import Path


def test_paper_dashboard_has_coin_level_decision_explorer_controls():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    for element_id in (
        "decisionSearch",
        "decisionFilter",
        "decisionSort",
        "expandDecisionsBtn",
        "collapseDecisionsBtn",
        "decisionMatchCount",
        "activityList",
    ):
        assert f'id="{element_id}"' in dashboard

    for feature in (
        "buildDecisionRecords",
        "renderDecisionExplorer",
        "renderPairDecision",
        "renderCycleDecision",
        "gemini_market_context_not_suitable_for_long_spot",
        "eligible_universe_exceeds_research_capacity",
        "Python পর্যন্ত গেছে",
        "কোনো coin evaluate হয়নি",
    ):
        assert feature in dashboard


def test_paper_dashboard_keeps_decision_history_read_only():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    assert 'request("activity?limit=100")' in dashboard
    assert 'request("performance")' in dashboard
    assert 'request("portfolio?limit=20")' in dashboard
    assert 'request("scheduler")' in dashboard
    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
