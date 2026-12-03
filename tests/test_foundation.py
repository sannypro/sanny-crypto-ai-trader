from fastapi.testclient import TestClient

from sanny_crypto.config import Settings
from sanny_crypto.core.modes import SignalSide, StrategyHorizon, TradingMode
from sanny_crypto.main import app


def test_api_health_is_up_and_defaults_to_paper():
    response = TestClient(app).get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["trading_mode"] == "paper"
    assert body["live_trading_enabled"] is False


def test_live_mode_cannot_be_enabled_by_mode_name_alone():
    try:
        Settings(trading_mode="live", live_trading_enabled=False)
    except ValueError as exc:
        assert "LIVE_TRADING_ENABLED=true" in str(exc)
    else:
        raise AssertionError("Unsafe live configuration was accepted")


def test_shared_enums_are_stable():
    assert TradingMode.PAPER == "paper"
    assert StrategyHorizon.SCALPING == "scalping"
    assert SignalSide.HOLD == "hold"
