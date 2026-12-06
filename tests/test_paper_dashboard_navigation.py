from pathlib import Path


def _dashboard_text():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def _dashboard_css():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "dashboard_terminal.css"
    ).read_text(encoding="utf-8")


def test_dashboard_uses_five_exchange_style_workspaces_instead_of_sidebar():
    dashboard = _dashboard_text()

    for marker in (
        'workspaceNav.className="dashboard-workspace-nav"',
        'workspaceNav.id="dashboardWorkspaceNavigation"',
        'workspaceNav.setAttribute("aria-label","Main workspaces")',
        'workspaceNav.setAttribute("role","tablist")',
        'button.className="workspace-tab"',
        'button.setAttribute("role","tab")',
        'title:"Command Center"',
        'title:"Trading & Portfolio"',
        'title:"AI Intelligence"',
        'title:"Research Lab"',
        'title:"System Control"',
    ):
        assert marker in dashboard

    for feature in (
        '"dataReadiness":"overview"',
        '"account":"overview"',
        '"bitbankAccount":"trading"',
        '"activity":"trading"',
        '"strategy":"trading"',
        '"portfolio":"trading"',
        '"orders":"trading"',
        '"schedulerPanel":"trading"',
        '"bot-logs":"intelligence"',
        '"decisions":"intelligence"',
        '"research":"research"',
        '"guide":"system"',
    ):
        assert feature in dashboard


def test_workspace_navigation_uses_distinct_routes_and_browser_history():
    dashboard = _dashboard_text()

    for page in ("overview", "trading", "intelligence", "research", "system"):
        assert f'id:"{page}"' in dashboard

    for behavior in (
        'const routeFor=(page)=>"#/dashboard/"+page;',
        'window.history.pushState({dashboardPage:page},"",routeFor(page))',
        'window.addEventListener("popstate"',
        'window.addEventListener("hashchange"',
        'const pageFromLocation=()=>',
        'view.hidden=id!==page;',
        'button.setAttribute("aria-current","page")',
        'button.setAttribute("aria-selected",active?"true":"false")',
    ):
        assert behavior in dashboard

    assert "scrollIntoView(" not in dashboard
    assert "sidebar.id=" not in dashboard
    assert "mobileToggle.id=" not in dashboard


def test_workspace_navigation_is_accessible_on_mobile_and_desktop():
    dashboard = _dashboard_text()
    css = _dashboard_css()

    for behavior in (
        'workspaceNav.setAttribute("aria-label","Main workspaces")',
        'button.setAttribute("role","tab")',
        'button.setAttribute("aria-selected"',
        'view.setAttribute("role","region")',
        'view.setAttribute("aria-label",item.title)',
    ):
        assert behavior in dashboard

    assert ".dashboard-workspace-nav" in css
    assert "position:fixed" in css
    assert "grid-template-columns:repeat(5,minmax(0,1fr))" in css
    assert "@media(max-width:760px)" in css


def test_new_navigation_does_not_change_paper_trading_api_behavior():
    dashboard = _dashboard_text()

    for feature in (
        'id="runNowBtn"',
        'request("scheduler/run-now"',
        'request("activity?limit=100")',
        'request("portfolio?limit=20")',
        "setInterval(refreshDashboard,30000)",
        "LIVE ORDERS OFF",
        "This dashboard is read-only",
    ):
        assert feature in dashboard

    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard


def test_mobile_dashboard_is_touch_first_and_readable_instead_of_scaled_desktop():
    root = Path(__file__).parents[1] / "src" / "sanny_crypto" / "static"
    dashboard = (root / "paper_dashboard.html").read_text(encoding="utf-8")
    css = (root / "dashboard_terminal.css").read_text(encoding="utf-8")

    for phrase in (
        'mobileTitle:"Home"',
        'mobileTitle:"Trading"',
        'mobileTitle:"AI"',
        'mobileTitle:"Research"',
        'mobileTitle:"System"',
        'workspace-tab-label-mobile',
        'workspace-tab-label-full',
    ):
        assert phrase in dashboard

    for marker in (
        "@media(max-width:760px)",
        "position:fixed",
        "min-height:66px",
        "min-height:52px",
        "font-size:16px",
        "grid-template-columns:minmax(0,1fr)",
        "env(safe-area-inset-bottom)",
        "(max-device-width:760px)",
        "(max-device-width:420px)",
        "-webkit-overflow-scrolling:touch",
        "font-size:12px",
        "min-height:44px",
    ):
        assert marker in css

    assert 'content="width=device-width,initial-scale=1,viewport-fit=cover"' in dashboard


def test_dashboard_uses_compiled_tailwind_and_responsive_utility_layout():
    root = Path(__file__).parents[1] / "src" / "sanny_crypto"
    html = (root / "static" / "paper_dashboard.html").read_text(encoding="utf-8")
    main = (root / "main.py").read_text(encoding="utf-8")
    config = (Path(__file__).parents[1] / "tailwind.config.cjs").read_text(encoding="utf-8")
    build = (Path(__file__).parents[1] / "package.json").read_text(encoding="utf-8")

    assert "cdn.tailwindcss.com" not in html
    assert "/dashboard-tailwind.css?v=1" in main
    assert '"/dashboard-tailwind.css"' in main
    assert "applyTailwindResponsiveLayout();" in html
    for utility in ("sm:!grid-cols-2", "lg:!grid-cols-4", "lg:!grid-cols-[246px_minmax(0,1fr)]", "!overflow-x-auto", "!bottom-[calc(env(safe-area-inset-bottom)+0.5rem)]"):
        assert utility in html
    assert "paper_dashboard.html" in config
    assert "tailwindcss" in build
