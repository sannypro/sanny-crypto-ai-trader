from pathlib import Path


def _dashboard_text():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def test_dashboard_has_animated_section_transitions_and_reduced_motion_support():
    dashboard = _dashboard_text()

    for marker in (
        "@keyframes panelRise",
        ".dashboard-view.view-enter .metric-card",
        "view.classList.add(\"view-enter\")",
        "window.setTimeout(()=>view.classList.remove(\"view-enter\"),900)",
        "@media(prefers-reduced-motion:reduce)",
        "animation:none!important",
    ):
        assert marker in dashboard


def test_dashboard_has_accessible_toast_notifications():
    dashboard = _dashboard_text()

    for marker in (
        "function showToast(title,message=\"\",type=\"success\",duration=4200)",
        'toastRegion.id="dashboardToastRegion"',
        'toastRegion.setAttribute("aria-live","polite")',
        'toast.setAttribute("role",type==="error"?"alert":"status")',
        "toast.className=\"dashboard-toast \"",
        "toast-progress",
        "toast-close",
        "toast.addEventListener(\"mouseenter\"",
        "toast.addEventListener(\"mouseleave\"",
        "@keyframes toastEnter",
        "@keyframes toastExit",
    ):
        assert marker in dashboard


def test_toasts_cover_auth_refresh_and_paper_cycle_without_live_orders():
    dashboard = _dashboard_text()

    for marker in (
        'showToast(creatingPassword?"Password created":"Welcome back"',
        'showToast("Login failed"',
        'showToast("Logged out"',
        'showToast("Paper cycle started"',
        'showToast(state==="filled"?"Paper trade filled"',
        'showToast("Paper cycle could not finish"',
        "if(showNotice)showToast(",
        '$("refreshBtn").addEventListener("click",()=>refreshDashboard(true))',
        'request("scheduler/run-now"',
    ):
        assert marker in dashboard

    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
