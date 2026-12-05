from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from sanny_crypto.intelligence.engine import MarketIntelligenceEngine
from sanny_crypto.intelligence.gemini import (
    GeminiInterpretationError,
    GeminiMarketInterpretation,
    GeminiPrimaryMarketAnalysis,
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
            text=GeminiMarketInterpretation(
                summary="A persistent upward trend is present in the supplied metrics.",
                observations=["ADX and directional indicators support the trend."],
                risk_flags=["The analysis uses historical candles only."],
                uncertainty="This does not predict future prices.",
            ).model_dump_json()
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


class _FakePrimaryModels:
    async def generate_content(self, *, model, contents, config):
        assert "PRIMARY market analyst" in contents
        assert "Raw market snapshot" in contents
        return SimpleNamespace(
            text=GeminiPrimaryMarketAnalysis(
                market_bias="bullish",
                trend_state="uptrend",
                momentum_state="positive",
                volatility_risk="moderate",
                liquidity_risk="low",
                news_risk="low",
                thesis="The submitted snapshot shows positive current structure.",
                observations=["Closed candles are directionally aligned."],
                risk_flags=[],
                data_gaps=[],
                abstain=False,
            ).model_dump_json()
        )


class _FakePrimaryAsyncClient:
    def __init__(self):
        self.models = _FakePrimaryModels()
        self.closed = False

    async def aclose(self):
        self.closed = True


class _FakePrimaryClient:
    def __init__(self):
        self.aio = _FakePrimaryAsyncClient()
        self.closed = False

    def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_gemini_primary_market_analysis_returns_structured_thesis_and_closes_client():
    client = _FakePrimaryClient()
    interpreter = GeminiMarketInterpreter(
        SecretStr("not-a-real-key"),
        model="gemini-3.8-flash",
        client_factory=lambda key: client,
    )
    result = await interpreter.analyze_market({
        "pair": "btc_jpy",
        "closed_candles": {"1min": [{"close": "100"}]},
        "ticker": {"last": "100"},
    })

    assert result.market_bias == "bullish"
    assert result.abstain is False
    assert client.aio.closed is True
    assert client.closed is True



class _FakeProviderUnavailable(RuntimeError):
    code = 503


class _FailingPrimaryModels:
    def __init__(self):
        self.calls = 0

    async def generate_content(self, *, model, contents, config):
        self.calls += 1
        raise _FakeProviderUnavailable("service unavailable; do not persist this message")


@pytest.mark.asyncio
async def test_gemini_primary_failure_retries_once_and_retains_only_safe_diagnostics(monkeypatch):
    clients = []
    failing_models = []
    sleeps = []

    async def no_wait(delay):
        sleeps.append(delay)

    def client_factory(key):
        client = _FakePrimaryClient()
        models = _FailingPrimaryModels()
        client.aio.models = models
        clients.append(client)
        failing_models.append(models)
        return client

    monkeypatch.setattr("sanny_crypto.intelligence.gemini.asyncio.sleep", no_wait)
    interpreter = GeminiMarketInterpreter(
        SecretStr("not-a-real-key"),
        model="gemini-3.8-flash",
        fallback_model=None,
        client_factory=client_factory,
    )

    with pytest.raises(GeminiInterpretationError) as caught:
        await interpreter.analyze_market({"pair": "btc_jpy"})

    error = caught.value
    assert error.provider_error_type == "_FakeProviderUnavailable"
    assert error.http_status_code == 503
    assert "service unavailable" not in str(error)
    assert [models.calls for models in failing_models] == [1, 1]
    assert sleeps == [1.0]
    assert len(clients) == 2
    assert all(client.aio.closed and client.closed for client in clients)


@pytest.mark.asyncio
async def test_gemini_primary_analysis_retries_transient_503_then_succeeds(monkeypatch):
    clients = []
    sleeps = []

    async def no_wait(delay):
        sleeps.append(delay)

    def client_factory(key):
        client = _FakePrimaryClient()
        if not clients:
            client.aio.models = _FailingPrimaryModels()
        clients.append(client)
        return client

    monkeypatch.setattr("sanny_crypto.intelligence.gemini.asyncio.sleep", no_wait)
    interpreter = GeminiMarketInterpreter(
        SecretStr("not-a-real-key"),
        model="gemini-3.8-flash",
        client_factory=client_factory,
    )

    result = await interpreter.analyze_market({"pair": "btc_jpy"})

    assert result.market_bias == "bullish"
    assert len(clients) == 2
    assert all(client.aio.closed and client.closed for client in clients)
    assert sleeps == [1.0]


class _FakeRateLimited(RuntimeError):
    code = 429


class _RateLimitedPrimaryModels:
    def __init__(self):
        self.calls = 0

    async def generate_content(self, *, model, contents, config):
        self.calls += 1
        raise _FakeRateLimited("quota exceeded; do not persist this message")


@pytest.mark.asyncio
async def test_gemini_primary_analysis_does_not_retry_rate_limit(monkeypatch):
    client = _FakePrimaryClient()
    rate_limited_models = _RateLimitedPrimaryModels()
    client.aio.models = rate_limited_models
    sleeps = []

    async def no_wait(delay):
        sleeps.append(delay)

    monkeypatch.setattr("sanny_crypto.intelligence.gemini.asyncio.sleep", no_wait)
    interpreter = GeminiMarketInterpreter(
        SecretStr("not-a-real-key"),
        model="gemini-3.8-flash",
        fallback_model=None,
        client_factory=lambda key: client,
    )

    with pytest.raises(GeminiInterpretationError) as caught:
        await interpreter.analyze_market({"pair": "btc_jpy"})

    assert caught.value.http_status_code == 429
    assert rate_limited_models.calls == 1
    assert sleeps == []
    assert "quota exceeded" not in str(caught.value)
    assert client.aio.closed is True
    assert client.closed is True



class _InvalidParsedPrimaryModels:
    async def generate_content(self, *, model, contents, config):
        return SimpleNamespace(text='{"market_bias":"SENSITIVE_RESPONSE_VALUE_MUST_NOT_BE_LOGGED"}')


@pytest.mark.asyncio
async def test_gemini_primary_validation_error_exposes_only_field_path_and_error_code():
    client = _FakePrimaryClient()
    client.aio.models = _InvalidParsedPrimaryModels()
    interpreter = GeminiMarketInterpreter(
        SecretStr("not-a-real-key"),
        client_factory=lambda key: client,
    )

    with pytest.raises(GeminiInterpretationError) as caught:
        await interpreter.analyze_market({"pair": "btc_jpy"})

    error = caught.value
    assert error.provider_error_type == "ValidationError"
    assert {"field": "market_bias", "error_type": "literal_error"} in error.validation_error_fields
    assert len(error.validation_error_fields) <= 5
    assert "SENSITIVE_RESPONSE_VALUE_MUST_NOT_BE_LOGGED" not in repr(error.validation_error_fields)
    assert "SENSITIVE_RESPONSE_VALUE_MUST_NOT_BE_LOGGED" not in str(error)
    assert client.aio.closed is True
    assert client.closed is True





@pytest.mark.asyncio
async def test_primary_503_uses_gemini_35_flash_lite_fallback(monkeypatch):
    clients = []
    model_calls = []
    sleeps = []

    async def no_wait(delay):
        sleeps.append(delay)

    class ModelAwareModels:
        async def generate_content(self, *, model, contents, config):
            model_calls.append(model)
            if model == "gemini-3.8-flash":
                raise _FakeProviderUnavailable("temporary provider failure")
            return await _FakePrimaryModels().generate_content(
                model=model, contents=contents, config=config
            )

    def client_factory(key):
        client = _FakePrimaryClient()
        client.aio.models = ModelAwareModels()
        clients.append(client)
        return client

    monkeypatch.setattr("sanny_crypto.intelligence.gemini.asyncio.sleep", no_wait)
    interpreter = GeminiMarketInterpreter(
        SecretStr("not-a-real-key"),
        model="gemini-3.8-flash",
        client_factory=client_factory,
    )

    result = await interpreter.analyze_market({"pair": "btc_jpy"})

    assert result.market_bias == "bullish"
    assert model_calls == [
        "gemini-3.8-flash",
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
    ]
    assert interpreter.last_model_used == "gemini-3.5-flash-lite"
    assert interpreter.last_fallback_used is True
    assert interpreter.last_provider_errors == [{
        "provider": "gemini",
        "model": "gemini-3.8-flash",
        "error_type": "_FakeProviderUnavailable",
        "http_status_code": 503,
    }]
    assert sleeps == [1.0]
    assert len(clients) == 3
    assert all(client.aio.closed and client.closed for client in clients)

@pytest.mark.asyncio
async def test_invalid_primary_structured_output_falls_back_to_flash_lite():
    clients = []
    model_calls = []

    class ModelAwareModels:
        async def generate_content(self, *, model, contents, config):
            model_calls.append(model)
            if model == "gemini-3.8-flash":
                return SimpleNamespace(text='{"market_bias":"not-a-valid-bias"}')
            return await _FakePrimaryModels().generate_content(
                model=model, contents=contents, config=config
            )

    def client_factory(key):
        client = _FakePrimaryClient()
        client.aio.models = ModelAwareModels()
        clients.append(client)
        return client

    interpreter = GeminiMarketInterpreter(
        SecretStr("not-a-real-key"),
        model="gemini-3.8-flash",
        client_factory=client_factory,
    )

    result = await interpreter.analyze_market({"pair": "btc_jpy"})

    assert result.market_bias == "bullish"
    assert model_calls == ["gemini-3.8-flash", "gemini-3.5-flash-lite"]
    assert interpreter.last_model_used == "gemini-3.5-flash-lite"
    assert interpreter.last_fallback_used is True
    assert len(clients) == 2
    assert all(client.aio.closed and client.closed for client in clients)


@pytest.mark.asyncio
async def test_primary_client_uses_bounded_timeout_and_disables_nested_sdk_retries(monkeypatch):
    from google import genai

    captured = {}
    client = _FakePrimaryClient()

    def fake_client_factory(**kwargs):
        captured.update(kwargs)
        return client

    monkeypatch.setattr(genai, "Client", fake_client_factory)
    interpreter = GeminiMarketInterpreter(SecretStr("not-a-real-key"))

    result = await interpreter.analyze_market({"pair": "btc_jpy"})

    assert result.market_bias == "bullish"
    options = captured["http_options"]
    assert options.timeout == 90_000
    assert options.retry_options.attempts == 1
    assert client.aio.closed is True
    assert client.closed is True

class _DetailedQuotaError(RuntimeError):
    code = 429
    details = {
        "error": {
            "message": "You exceeded your current quota.",
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [{
                        "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                        "quotaId": "GenerateRequestsPerDayPerModel-FreeTier",
                        "quotaValue": "20",
                        "quotaDimensions": {
                            "model": "gemini-3.8-flash",
                            "location": "global",
                        },
                    }],
                },
                {
                    "@type": "type.googleapis.com/google.rpc.RetryInfo",
                    "retryDelay": "12.5s",
                },
            ],
        }
    }


class _DetailedQuotaModels:
    async def generate_content(self, *, model, contents, config):
        raise _DetailedQuotaError("private provider error message must not be persisted")


@pytest.mark.asyncio
async def test_gemini_error_exposes_only_safe_quota_and_retry_metadata():
    client = _FakePrimaryClient()
    client.aio.models = _DetailedQuotaModels()
    interpreter = GeminiMarketInterpreter(
        SecretStr("not-a-real-key"),
        model="gemini-3.8-flash",
        fallback_model=None,
        client_factory=lambda key: client,
    )

    with pytest.raises(GeminiInterpretationError) as caught:
        await interpreter.analyze_market({"pair": "btc_jpy"})

    diagnostics = caught.value.provider_diagnostics
    assert diagnostics == {
        "failure_category": "daily_quota_exhausted",
        "quota_id": "GenerateRequestsPerDayPerModel-FreeTier",
        "quota_metric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
        "quota_value": 20,
        "quota_model": "gemini-3.8-flash",
        "quota_location": "global",
        "retry_delay_seconds": 12.5,
    }
    assert "private provider error message" not in repr(diagnostics)
    assert "private provider error message" not in str(caught.value)
