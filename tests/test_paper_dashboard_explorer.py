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
        "loadOlderDecisionsBtn",
        "decisionPaginationNote",
        "activityList",
    ):
        assert f'id="{element_id}"' in dashboard

    for feature in (
        "buildDecisionRecords",
        "renderDecisionExplorer",
        "decisionPageGeneration",
        "decisionNextCursor",
        "decisionHasMore",
        "renderPairDecision",
        "renderCycleDecision",
        "pairFromReason",
        "market_snapshot_unavailable",
        "market_snapshot_build_failed",
        "Market data pending",
        "gemini_market_context_not_suitable_for_long_spot",
        "eligible_universe_exceeds_research_capacity",
        "Reached Python",
        "No coins were evaluated",
    ):
        assert feature in dashboard


def test_paper_dashboard_loads_full_private_decision_evidence_only_when_expanded():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    assert 'request("activity/"+encodeURIComponent(auditId))' in dashboard
    assert 'addEventListener("toggle"' in dashboard
    assert "loadDecisionDetailOnExpand(card)" in dashboard
    assert "decisionDetailCache.has(auditId)" in dashboard
    assert "decisionDetailRequests.has(auditId)" in dashboard
    assert "decisionDetailCache.clear()" in dashboard
    assert "function clearDecisionDetailSession()" in dashboard
    assert "clearDecisionDetailSession();" in dashboard
    assert 'data-audit-id="' in dashboard
    assert "Full evidence loads when this decision is expanded." in dashboard


def test_paper_dashboard_keeps_decision_history_read_only():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    assert 'request("activity?limit=20")' in dashboard
    assert "before_generated_at_ms" in dashboard
    assert "before_audit_id" in dashboard
    assert "function loadOlderDecisions()" in dashboard
    assert "append:true" in dashboard
    assert 'request("performance")' in dashboard
    assert 'request("portfolio?limit=20")' in dashboard
    assert 'request("scheduler")' in dashboard
    assert "scheduler.last_auto_entry_model" in dashboard
    assert "scheduler.last_auto_entry_result" not in dashboard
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
    assert "Market data pending · AI review not run" in dashboard
    assert "AI analysis not run / data pending" in dashboard
    assert 'r.type==="pair"&&!r.hasAI' in dashboard
    assert "Their names were not saved" not in dashboard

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
        "Latest cycle snapshot",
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
    assert "Available again" in dashboard
    assert "lastEntryStarted+120000" in dashboard
    assert "function waitForManualAutoEntryCycle(previousStartedAt)" in dashboard
    assert "await waitForManualAutoEntryCycle(previousStartedAt)" in dashboard
    assert "The cycle did not complete within 15 minutes" in dashboard
    assert "the scheduler did not claim the job within 30 seconds" in dashboard
    assert "manualRunCooldownUntil,startedAt+120000" in dashboard
    assert "let refreshPromise = null;" in dashboard
    assert "if(refreshPromise)return refreshPromise;" in dashboard
    assert "if(refreshPromise===task)" in dashboard
    assert "let dashboardSessionGeneration = 0;" in dashboard
    assert "sessionGeneration!==dashboardSessionGeneration" in dashboard
    assert dashboard.count("dashboardSessionGeneration+=1;") == 4
    assert "async function logout()" in dashboard
    assert "refreshPromise=null;" in dashboard
    assert "refreshPending" not in dashboard



def test_dashboard_uses_distinct_hash_routed_pages_instead_of_category_tabs():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    for page in ("overview", "trading", "intelligence", "research", "system"):
        assert f'id:"{page}"' in dashboard

    for feature_mapping in (
        '"bitbankAccount":"trading"',
        '"dataReadiness":"overview"',
        '"bot-logs":"intelligence"',
        '"decisions":"intelligence"',
        '"research":"research"',
        '"guide":"system"',
    ):
        assert feature_mapping in dashboard

    for feature in (
        'id="dashboardCategoryTabs"',
        'id="dashboardCategoryViews"',
        "function setupDashboardCategories()",
        'const routeFor=(page)=>"#/dashboard/"+page;',
        'window.history.pushState({dashboardPage:page},"",routeFor(page))',
        'window.addEventListener("popstate"',
        'window.addEventListener("hashchange"',
        '"bitbankAccount":"trading"',
        '"dataReadiness":"overview"',
        'providerCard.remove()',
        'root.dataset.activePage=page',
        'tabs.hidden=true;',
    ):
        assert feature in dashboard

    assert "scrollIntoView(" not in dashboard
    assert 'class="dashboard-nav"' not in dashboard
    assert "dashboard-view[hidden]{display:none!important}" in dashboard
