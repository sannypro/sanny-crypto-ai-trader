from pathlib import Path


def _dashboard_text():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def test_dashboard_has_professional_categorized_sidebar_navigation():
    dashboard = _dashboard_text()

    for marker in (
        'sidebar.id="dashboardSidebar"',
        'mobileToggle.id="dashboardMenuToggle"',
        'backdrop.id="dashboardSidebarBackdrop"',
        'layout.className="dashboard-layout"',
        'mobileBar.className="dashboard-mobile-bar"',
        'Main dashboard menu',
        'WORKSPACE',
        'TRADING',
        'AI INTELLIGENCE',
        'RESEARCH',
        'SYSTEM',
        'Account Summary',
        'Trading Activity',
        'Portfolio',
        'Strategy Performance',
        'Paper Orders',
        'Scheduler Health',
        'Position Timeline',
        'Coin-wise Decisions',
        'Skipped Coin Outcomes',
        'AI Providers',
        'User Guide',
    ):
        assert marker in dashboard


def test_sidebar_navigation_targets_existing_dashboard_sections():
    dashboard = _dashboard_text()

    for target in (
        'target:"bot-overview"',
        'target:"account"',
        'target:"bitbankAccount"',
        'target:"activity"',
        'target:"portfolio"',
        'target:"strategy"',
        'target:"orders"',
        'target:"schedulerPanel"',
        'target:"bot-logs"',
        'target:"decisions"',
        'target:"research"',
        'target:"flowGemini"',
        'target:"guide"',
    ):
        assert target in dashboard

    for behavior in (
        "const setActiveMenu=(category,targetId)=>",
        "const closeMobileMenu=(restoreFocus=false)=>{",
        'event.key==="Escape"',
        'mobileToggle.setAttribute("aria-expanded"',
        'target.scrollIntoView({behavior:reduceMotion?"auto":"smooth",block:"start"})',
    ):
        assert behavior in dashboard


def test_categorized_menu_does_not_change_paper_trading_api_behavior():
    dashboard = _dashboard_text()

    for feature in (
        'id="runNowBtn"',
        'request("scheduler/run-now"',
        'request("activity?limit=100")',
        'request("portfolio?limit=20")',
        'setInterval(refreshDashboard,30000)',
        "LIVE ORDERS OFF",
        "This dashboard is read-only",
    ):
        assert feature in dashboard

    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
