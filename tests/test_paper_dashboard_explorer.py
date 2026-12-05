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
        "pairFromReason",
        "market_snapshot_unavailable",
        "market_snapshot_build_failed",
        "Market data pending",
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

def test_paper_dashboard_maps_market_data_blockers_back_to_the_correct_pair():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    assert "function pairFromReason(reason)" in dashboard
    assert r"/^market_snapshot_unavailable:([a-z0-9]+_jpy):/" in dashboard
    assert r"/^market_snapshot_build_failed:([a-z0-9]+_jpy):/" in dashboard
    assert 'pairBelongsToReason' not in dashboard
    assert "pairFromReason(reason)" in dashboard
    assert "Market data pending · AI review হয়নি" in dashboard
    assert "AI analysis হয়নি / data pending" in dashboard
    assert 'r.type==="pair"&&!r.hasAI' in dashboard
    assert "তাদের নাম সংরক্ষিত হয়নি" not in dashboard

def test_paper_dashboard_shows_position_manager_activity_without_triggering_actions():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    for element_id in (
        "positionActivityCount",
        "positionActivityNote",
        "positionActivityList",
    ):
        assert f'id="{element_id}"' in dashboard

    for feature in (
        "function renderPositionActivity(scheduler,portfolio)",
        "scheduler?.last_result",
        "no_exit_level_triggered",
        "take_profit_partial",
        "effective_stop_price_jpy",
        "remaining_quantity",
        "renderPositionActivity(sched,port)",
        "সর্বশেষ cycle-এর snapshot",
    ):
        assert feature in dashboard

    assert 'request("manage"' not in dashboard
    assert 'request("execute"' not in dashboard


def test_dashboard_renders_latest_cycle_intelligence_at_a_glance():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    for element_id in (
        "cycleInsight",
        "cycleInsightHeadline",
        "cycleInsightCopy",
        "cycleEligible",
        "cycleAIReviewed",
        "cyclePythonChecked",
        "cycleSelected",
        "cycleStages",
        "cycleTopReasons",
        "cycleNextRun",
    ):
        assert f'id="{element_id}"' in dashboard

    assert "function renderCycleInsight(activity,scheduler)" in dashboard
    assert "renderCycleInsight(act,sched)" in dashboard
    assert "aria-live=\"polite\"" in dashboard
    assert "@media(max-width:620px)" in dashboard
    assert "@media(prefers-reduced-motion:reduce)" in dashboard


def test_manual_run_button_is_part_of_authenticated_overview():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    assert 'id="runNowBtn"' in dashboard
    assert 'request("scheduler/run-now"' in dashboard
    assert "function updateRunNowControl()" in dashboard
    assert "manualRunCooldownUntil" in dashboard
    assert "আবার চালানো যাবে" in dashboard
    assert "lastEntryStarted+120000" in dashboard
    assert "function waitForManualAutoEntryCycle(previousStartedAt)" in dashboard
    assert "await waitForManualAutoEntryCycle(previousStartedAt)" in dashboard
    assert "১৫ মিনিটেও cycle completion পাওয়া যায়নি" in dashboard
    assert "৩০ সেকেন্ডেও scheduler job claim হয়নি" in dashboard
    assert "manualRunCooldownUntil,startedAt+120000" in dashboard
    assert "refreshPending=true" in dashboard
    assert "if(refreshPending&&connected)" in dashboard



def test_dashboard_uses_simple_category_tabs_instead_of_a_long_single_page():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    for category in ("overview", "trading", "decisions", "research", "system"):
        assert f'data-category="{category}"' in dashboard
    assert "view.dataset.categoryView=item.id" in dashboard

    for feature in (
        'id="dashboardCategoryTabs"',
        'id="dashboardCategoryViews"',
        "function setupDashboardCategories()",
        '"bot-logs":"decisions"',
        'account:"overview"',
        'activity:"trading"',
        'research:"research"',
        'guide:"system"',
        'providerCard.remove()',
        'root.dataset.activeCategory=category',
    ):
        assert feature in dashboard

    assert 'class="dashboard-nav"' not in dashboard
    assert "dashboard-view[hidden]{display:none!important}" in dashboard
    assert "category-tab.active" in dashboard
