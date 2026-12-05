from pathlib import Path


def dashboard_html() -> str:
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def test_dashboard_quick_navigation_targets_every_primary_section():
    dashboard = dashboard_html()
    section_ids = (
        "overview",
        "account",
        "activity",
        "portfolio",
        "decision-log",
        "shadow-lab",
        "guide",
    )

    assert 'class="workspace-nav"' in dashboard
    assert 'aria-label="Dashboard quick navigation"' in dashboard
    for section_id in section_ids:
        assert f'href="#{section_id}"' in dashboard
        assert f'id="{section_id}"' in dashboard


def test_dashboard_navigation_is_mobile_friendly_and_tracks_active_section():
    dashboard = dashboard_html()

    assert ".workspace-nav{position:sticky" in dashboard
    assert "overflow-x:auto" in dashboard
    assert "@media(max-width:560px)" in dashboard
    assert 'new IntersectionObserver(' in dashboard
    assert 'setAttribute("aria-current","location")' in dashboard
    assert 'class="skip-link"' in dashboard


def test_dashboard_navigation_keeps_paper_dashboard_read_only():
    dashboard = dashboard_html()

    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
    assert 'PAPER MODE · LIVE ORDERS OFF' in dashboard
