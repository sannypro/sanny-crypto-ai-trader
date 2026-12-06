from pathlib import Path


def _dashboard_text():
    return (
        Path(__file__).parents[1]
        / "src"
        / "sanny_crypto"
        / "static"
        / "paper_dashboard.html"
    ).read_text(encoding="utf-8")


def test_bitbank_account_panel_is_separate_and_read_only():
    dashboard = _dashboard_text()

    for marker in (
        'id="bitbankAccount"',
        'id="bitbankAccountPanel"',
        'id="refreshBitbankAccountBtn"',
        'id="bitbankAccountStatus"',
        'id="bitbankAccountAssets"',
        'id="bitbankAccountUpdated"',
        "Actual exchange balances",
        "separate from your paper account",
        "READ ONLY",
        "No orders or withdrawals are available here",
        '"bitbankAccount":"bitbank-account"',
    ):
        assert marker in dashboard

    assert 'fetch("/api/v1/bitbank/account/assets"' in dashboard
    assert 'credentials:"same-origin"' in dashboard
    assert 'cache:"no-store"' in dashboard
    assert "body.read_only!==true||body.live_trading_enabled!==false" in dashboard


def test_bitbank_account_refresh_is_manual_and_never_changes_paper_ledger():
    dashboard = _dashboard_text()

    assert (
        '$("refreshBitbankAccountBtn").addEventListener("click",refreshBitbankAccount);'
        in dashboard
    )
    refresh_function = dashboard.split(
        "async function refreshDashboard(showNotice=false){", 1
    )[1].split("async function connect(){", 1)[0]
    assert "/api/v1/bitbank/account/assets" not in refresh_function
    assert 'request("execute"' not in dashboard
    assert 'request("manage"' not in dashboard
    assert "LIVE ORDERS OFF" in dashboard


def test_bitbank_account_errors_never_leave_old_balances_visible_as_current():
    dashboard = _dashboard_text()

    assert 'No current exchange balance is displayed.' in dashboard
    assert 'No successful refresh in this request.' in dashboard
    assert 'error.status===503' in dashboard
    assert 'error.status===401' in dashboard


def test_paper_account_summary_stays_in_overview_before_real_bitbank_account():
    dashboard = _dashboard_text()
    account_heading = dashboard.index('id="account"')
    paper_equity = dashboard.index('id="equity"')
    bitbank_heading = dashboard.index('id="bitbankAccount"')
    bitbank_panel = dashboard.index('id="bitbankAccountPanel"')
    trading_activity = dashboard.index('id="activity"')

    assert account_heading < paper_equity < bitbank_heading < bitbank_panel < trading_activity
