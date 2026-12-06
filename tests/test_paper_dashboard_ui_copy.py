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
        "Market Data Health",
        "Account Summary",
        "Bitbank Account",
        "Trading Activity",
        "Portfolio",
        "Strategy Performance",
        "Paper Orders",
        "Scheduler Health",
        "Position Timeline",
        "Coin-wise Decisions",
        "Skipped Coin Outcomes",
        "AI Providers",
        "User Guide",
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


def test_initial_dashboard_page_does_not_force_section_scrolling():
    dashboard = _dashboard_text()

    assert 'const initialPage=pageFromLocation();' in dashboard
    assert 'activate(initialPage,false);' in dashboard
    assert 'window.history.replaceState({dashboardPage:initialPage},"",routeFor(initialPage));' in dashboard
    assert 'target.scrollIntoView(' not in dashboard
    assert 'window.addEventListener("popstate"' in dashboard
    assert 'window.addEventListener("hashchange"' in dashboard


def test_page_views_and_mobile_navigation_are_accessible():
    dashboard = _dashboard_text()

    assert 'view.setAttribute("role","region")' in dashboard
    assert 'view.setAttribute("aria-label",item.title)' in dashboard
    assert 'tabs.hidden=true;' in dashboard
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
