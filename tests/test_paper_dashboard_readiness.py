import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest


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
        "Latest candle is old",
        "This is a read-only check",
        "does not mean the coin is a good buy",
    ):
        assert phrase in dashboard


def test_market_data_health_is_grouped_in_the_command_center_and_manual_only():
    dashboard = _dashboard_text()

    assert (
        'fetch("/api/v1/market-data/readiness/market-wide?limit=200"'
        in dashboard
    )
    assert (
        '$("refreshReadinessBtn").addEventListener("click",refreshDataReadiness);'
        in dashboard
    )
    assert '"dataReadiness":"overview"' in dashboard
    assert '"bot-overview":"overview"' in dashboard
    assert 'page:"market-data"' not in dashboard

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


class _InlineScriptCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self._inside_script = False
        self._current = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "script":
            self._inside_script = True
            self._current = []

    def handle_data(self, data):
        if self._inside_script:
            self._current.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "script" and self._inside_script:
            script = "".join(self._current).strip()
            if script:
                self.scripts.append(script)
            self._inside_script = False
            self._current = []


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_dashboard_inline_javascript_has_valid_syntax():
    parser = _InlineScriptCollector()
    parser.feed(_dashboard_text())

    assert parser.scripts
    for script in parser.scripts:
        result = subprocess.run(
            [shutil.which("node"), "--check", "-"],
            input=script,
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr


def test_dashboard_pauses_background_polling_when_hidden_and_refreshes_on_return():
    dashboard = _dashboard_text()

    assert "function startDashboardPolling()" in dashboard
    assert 'document.addEventListener("visibilitychange"' in dashboard
    assert 'document.visibilityState==="hidden"' in dashboard
    assert 'document.visibilityState==="visible"' in dashboard
    assert "clearInterval(timer);timer=null;" in dashboard
    assert "startDashboardPolling();" in dashboard
    assert "void refreshDashboard();" in dashboard
    assert "timer=setInterval(refreshDashboard,30000);" in dashboard
    assert dashboard.count("startDashboardPolling();") >= 4
