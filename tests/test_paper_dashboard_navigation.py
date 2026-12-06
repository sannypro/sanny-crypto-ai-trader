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


def test_sidebar_uses_distinct_page_routes_instead_of_section_scrolling():
    dashboard = _dashboard_text()

    for page in (
        "overview",
        "market-data",
        "account",
        "bitbank-account",
        "activity",
        "portfolio",
        "strategy",
        "orders",
        "scheduler",
        "timeline",
        "decisions",
        "research",
        "providers",
        "guide",
    ):
        assert f'page:"{page}"' in dashboard
        assert f'data-page-view="{page}"' in dashboard or f'id="dashboard-page-{page}"' in dashboard

    for behavior in (
        'const routeFor=(page)=>"#/dashboard/"+page;',
        'window.history.pushState({dashboardPage:page},"",routeFor(page))',
        'window.addEventListener("popstate"',
        'window.addEventListener("hashchange"',
        'const pageFromLocation=()=>',
        'view.hidden=id!==page;',
        'button.setAttribute("aria-current","page")',
    ):
        assert behavior in dashboard

    assert "scrollIntoView(" not in dashboard
    assert 'tabs.hidden=true;' in dashboard


def test_dashboard_pages_keep_mobile_menu_accessible():
    dashboard = _dashboard_text()

    for behavior in (
        'const closeMobileMenu=(restoreFocus=false)=>{',
        'event.key==="Escape"',
        'mobileToggle.setAttribute("aria-expanded"',
        'if(restoreFocus)mobileToggle.focus();',
        'mobileToggle.setAttribute("aria-controls","dashboardSidebar")',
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
