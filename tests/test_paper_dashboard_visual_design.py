from pathlib import Path


def test_paper_dashboard_uses_tailwind_utilities_without_changing_trading_controls():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    assert 'cdn.tailwindcss.com' not in dashboard
    assert '<link rel="stylesheet" href="/dashboard-tailwind.css?v=1">' in dashboard
    config = (Path(__file__).parents[1] / "tailwind.config.cjs").read_text(encoding="utf-8")
    assert 'corePlugins: { preflight: false }' in config
    assert 'max-w-[1600px]' in dashboard
    assert 'backdrop-blur-xl' in dashboard
    assert 'hover:border-emerald-300/30' in dashboard
    assert 'id="runNowBtn"' in dashboard
    assert 'id="dashboardCategoryTabs"' in dashboard
    assert 'request("scheduler/run-now"' in dashboard
    assert 'request("activity?limit=100")' in dashboard


def test_paper_dashboard_keeps_reduced_motion_and_paper_only_notice():
    dashboard = (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")

    assert "@media(prefers-reduced-motion:reduce)" in dashboard
    assert "LIVE ORDERS OFF" in dashboard
    assert "simulated" in dashboard.lower()
    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
