from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from sanny_crypto.intelligence.engine import MarketIntelligenceEngine
from sanny_crypto.intelligence.gemini import (
    GeminiMarketInterpretation,
    GeminiMarketInterpreter,
    GeminiNotConfiguredError,
)
from sanny_crypto.analysis.models import AnalysisCandle


def _analysis():
    candles = []
    for index in range(70):
        close = 100 + index
        candles.append(
            AnalysisCandle(
                pair="btc_jpy",
                interval="1min",
                open=close,
                high=close + 1,
                low=close - 1,
                close=close,
                volume=10,
                timestamp=(index + 1) * 60_000,
                is_closed=True,
            )
        )
    return MarketIntelligenceEngine().analyze(candles)


class _FakeModels:
    def __init__(self):
        self.contents = None
        self.config = None

    async def generate_content(self, *, model, contents, config):
        self.contents = contents
        self.config = config
        return SimpleNamespace(
            parsed=GeminiMarketInterpretation(
                summary="A persistent upward trend is present in the supplied metrics.",
                observations=["ADX and directional indicators support the trend."],
                risk_flags=["The analysis uses historical candles only."],
                uncertainty="This does not predict future prices.",
            )
        )


class _FakeAsyncClient:
    def __init__(self):
        self.models = _FakeModels()
        self.closed = False

    async def aclose(self):
        self.closed = True


class _FakeClient:
    def __init__(self):
        self.aio = _FakeAsyncClient()
        self.closed = False

    def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_gemini_interpreter_uses_schema_and_closes_client():
    client = _FakeClient()
    interpreter = GeminiMarketInterpreter(
        SecretStr("not-a-real-key"),
        client_factory=lambda key: client,
    )
    result = await interpreter.interpret(_analysis())

    assert result.summary.startswith("A persistent")
    assert "Do not give buy/sell instructions" in client.aio.models.contents
    assert client.aio.closed is True
    assert client.closed is True


@pytest.mark.asyncio
async def test_gemini_interpreter_requires_api_key():
    interpreter = GeminiMarketInterpreter(None)
    with pytest.raises(GeminiNotConfiguredError):
        await interpreter.interpret(_analysis())
