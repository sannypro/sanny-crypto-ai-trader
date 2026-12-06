from pathlib import Path


def _dashboard_text():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def test_dashboard_copy_matches_the_new_five_workspace_information_architecture():
    dashboard = _dashboard_text()

    for phrase in (
        "Command Center",
        "Trading & Portfolio",
        "AI Intelligence",
        "Research Lab",
        "System Control",
        "Market Data Health",
        "Account Summary",
        "Bitbank account",
        "Trading activity",
        "Strategy attribution",
        "Open positions",
        "Recent Paper Orders",
        "Latest Bot Status",
        "Position activity timeline",
        "Coin-wise decision explorer",
        "What Happened to Coins the Bot Didn't Buy?",
        "Dashboard Guide",
        "AI fallback sequence",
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
        'Unknown: "+new Date()',
    ):
        assert broken_phrase not in dashboard


def test_tailwind_configuration_is_initialized_without_reference_error():
    dashboard = _dashboard_text()

    assert "cdn.tailwindcss.com" not in dashboard
    assert '<link rel="stylesheet" href="/dashboard-tailwind.css?v=1">' in dashboard
    config = (Path(__file__).parents[1] / "tailwind.config.cjs").read_text(encoding="utf-8")
    assert "corePlugins: { preflight: false }" in config


def test_initial_dashboard_workspace_does_not_force_section_scrolling():
    dashboard = _dashboard_text()

    assert 'const initialPage=pageFromLocation();' in dashboard
    assert 'activate(initialPage,false);' in dashboard
    assert 'window.history.replaceState({dashboardPage:initialPage},"",routeFor(initialPage));' in dashboard
    assert 'target.scrollIntoView(' not in dashboard
    assert 'window.addEventListener("popstate"' in dashboard
    assert 'window.addEventListener("hashchange"' in dashboard


def test_workspace_views_and_tabs_are_accessible():
    dashboard = _dashboard_text()

    assert 'view.setAttribute("role","region")' in dashboard
    assert 'view.setAttribute("aria-label",item.title)' in dashboard
    assert 'workspaceNav.setAttribute("role","tablist")' in dashboard
    assert 'button.setAttribute("role","tab")' in dashboard
    assert 'button.setAttribute("aria-selected"' in dashboard


def test_dashboard_keeps_toasts_motion_accessibility_and_paper_only_mode():
    dashboard = _dashboard_text()

    for feature in (
        "function showToast(",
        "@keyframes toastEnter",
        "@keyframes panelRise",
        "@media(prefers-reduced-motion:reduce)",
        "aria-live",
        "LIVE ORDERS OFF",
        "Paper Trading only",
        'request("scheduler/run-now"',
    ):
        assert feature in dashboard

    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
