from pathlib import Path


def _dashboard_text():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def test_market_data_health_panel_explains_all_readiness_states_in_plain_english():
    dashboard = _dashboard_text()

    for phrase in (
        'id="dataReadiness"',
        'id="refreshReadinessBtn"',
        'id="readinessReady"',
        'id="readinessPending"',
        'id="readinessStale"',
        'id="readinessGaps"',
        "Market Data Health",
        "Ready for research",
        "Need more history",
        "Old latest candle",
        "Missing candles",
        "READY",
        "PENDING_DATA",
        "STALE_DATA",
        "DATA_GAP",
        "Need more history",
        "Latest candle is old",
        "Missing candles",
        "This is a read-only check",
        "does not mean the coin is a good buy",
    ):
        assert phrase in dashboard


def test_market_data_health_uses_the_existing_endpoint_only_on_manual_click():
    dashboard = _dashboard_text()

    assert (
        'fetch("/api/v1/market-data/readiness/market-wide?limit=200"'
        in dashboard
    )
    assert (
        '$("refreshReadinessBtn").addEventListener("click",refreshDataReadiness);'
        in dashboard
    )
    assert 'dataReadiness:"overview"' in dashboard
    assert 'target:"dataReadiness"' in dashboard

    refresh_function = dashboard.split(
        "async function refreshDashboard(showNotice=false){", 1
    )[1].split("async function connect(){", 1)[0]
    assert "/api/v1/market-data/readiness/market-wide" not in refresh_function
    assert 'setInterval(refreshDashboard,30000)' in dashboard


def test_market_data_health_remains_read_only_and_does_not_change_trade_controls():
    dashboard = _dashboard_text()

    assert 'id="runNowBtn"' in dashboard
    assert "LIVE ORDERS OFF" in dashboard
    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
