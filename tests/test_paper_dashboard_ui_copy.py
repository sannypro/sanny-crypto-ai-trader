from pathlib import Path


def _dashboard_text():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def test_dashboard_category_copy_is_readable_and_consistent():
    dashboard = _dashboard_text()

    for phrase in (
        "Your bot at a glance",
        "Paper account & trading activity",
        "Why each coin was or was not selected",
        "What happened to skipped coins?",
        "System status & guidance",
        "No saved auto-entry decision is available yet.",
        "Next scheduled check:",
        "Last auto-entry state",
        "Last completed",
        "Blocked at stage",
        "Still tracking",
        "Top skip reasons",
    ):
        assert phrase in dashboard

    for broken_phrase in (
        "Bot-Unknown, Details cycle Details account-No records yet",
        "Unknown saved auto-entry decision Unknown",
        "Details audit Details",
        "Paper trade simulated Details",
        "Details auto-entry cycle No results available yet",
        "Auto paper bot Details",
        "Safety gate cycle Unknown",
        "No records yet No records yet No results available yet",
        "Paper BUY fill Details",
        "Performance refresh Details",
        "Unknown: \"+new Date()",
    ):
        assert broken_phrase not in dashboard


def test_tailwind_configuration_is_initialized_without_reference_error():
    dashboard = _dashboard_text()

    guard = dashboard.index("window.tailwind = window.tailwind || {};")
    config = dashboard.index("window.tailwind.config = {")
    cdn = dashboard.index("https://cdn.tailwindcss.com/3.4.17")
    assert guard < config < cdn


def test_initial_dashboard_view_does_not_force_scroll_and_tabs_support_keyboard():
    dashboard = _dashboard_text()

    assert 'activate("overview",false,null);' in dashboard
    assert 'activate("overview",false,"bot-overview")' not in dashboard
    assert 'tabs.addEventListener("keydown"' in dashboard
    for key in ("ArrowRight", "ArrowLeft", "Home", "End"):
        assert f'event.key==="{key}"' in dashboard


def test_category_tabs_have_accessible_panel_relationships():
    dashboard = _dashboard_text()

    assert 'view.setAttribute("role","tabpanel")' in dashboard
    assert 'view.setAttribute("aria-labelledby","dashboard-tab-"+item.id)' in dashboard
    assert 'tab.setAttribute("aria-controls",view.id)' in dashboard
    assert 'mobileToggle.setAttribute("aria-controls","dashboardSidebar")' in dashboard
    assert 'if(restoreFocus)mobileToggle.focus();' in dashboard


def test_dashboard_keeps_toasts_motion_accessibility_and_paper_only_mode():
    dashboard = _dashboard_text()

    for feature in (
        "function showToast(",
        "@keyframes toastEnter",
        "@keyframes panelRise",
        "@media(prefers-reduced-motion:reduce)",
        'aria-live',
        "LIVE ORDERS OFF",
        "Paper trading only",
        'request("scheduler/run-now"',
    ):
        assert feature in dashboard

    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
