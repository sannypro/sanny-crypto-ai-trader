import httpx
import pytest
from pydantic import SecretStr

from sanny_crypto.intelligence.gemini import GeminiInterpretationError, GeminiNotConfiguredError, GeminiPrimaryMarketAnalysis
from sanny_crypto.intelligence.multi_provider import MultiProviderMarketInterpreter


def _valid_json():
    return GeminiPrimaryMarketAnalysis(
        market_bias="bullish",
        trend_state="uptrend",
        momentum_state="positive",
        volatility_risk="moderate",
        liquidity_risk="low",
        news_risk="low",
        thesis="The supplied snapshot shows positive structure.",
        observations=["Closed candles are aligned."],
        risk_flags=[],
        data_gaps=[],
        abstain=False,
    ).model_dump_json()


class _GeminiUnavailable:
    is_configured = False
    last_model_used = None
    last_fallback_used = False

    async def analyze_market(self, snapshot):
        raise GeminiNotConfiguredError("not configured")


class _Response:
    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": _valid_json()}}]}


class _HttpClient:
    def __init__(self, *, timeout):
        self.timeout = timeout

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, url, *, headers, json):
        assert url.endswith("/chat/completions")
        assert headers["Authorization"].startswith("Bearer test-")
        assert json["response_format"] == {"type": "json_object"}
        return _Response()


async def test_groq_fallback_is_used_when_gemini_is_not_configured():
    interpreter = MultiProviderMarketInterpreter(
        gemini_interpreter=_GeminiUnavailable(),
        groq_api_key=SecretStr("test-key"),
        groq_fallback_enabled=True,
        http_client_factory=_HttpClient,
    )

    result = await interpreter.analyze_market({"pair": "btc_jpy"})

    assert result.market_bias == "bullish"
    assert interpreter.last_provider_used == "groq"
    assert interpreter.last_model_used == "groq:openai/gpt-oss-120b"
    assert interpreter.last_fallback_used is True


async def test_any_configured_fallback_makes_interpreter_configured():
    interpreter = MultiProviderMarketInterpreter(
        gemini_interpreter=_GeminiUnavailable(),
        openrouter_api_key=SecretStr("test-openrouter-key"),
    )

    assert interpreter.is_configured is True


async def test_no_provider_configured_fails_closed():
    interpreter = MultiProviderMarketInterpreter(gemini_interpreter=_GeminiUnavailable())

    assert interpreter.is_configured is False
    try:
        await interpreter.analyze_market({"pair": "btc_jpy"})
    except Exception as exc:
        assert "NO TRADE" in str(exc)
    else:
        raise AssertionError("Expected fail-closed provider error.")



async def test_openrouter_is_used_before_disabled_groq_fallback():
    interpreter = MultiProviderMarketInterpreter(
        gemini_interpreter=_GeminiUnavailable(),
        groq_api_key=SecretStr("test-groq-key"),
        openrouter_api_key=SecretStr("test-openrouter-key"),
        http_client_factory=_HttpClient,
    )

    result = await interpreter.analyze_market({"pair": "btc_jpy"})

    assert result.market_bias == "bullish"
    assert interpreter.last_provider_used == "openrouter"
    assert interpreter.last_model_used == "openrouter:openrouter/free"



def test_http_status_is_extracted_from_httpx_response():
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    response = httpx.Response(429, request=request)
    error = httpx.HTTPStatusError("rate limited", request=request, response=response)
    assert MultiProviderMarketInterpreter._http_status(error) == 429


async def test_disabled_groq_key_does_not_count_as_available_fallback():
    interpreter = MultiProviderMarketInterpreter(
        gemini_interpreter=_GeminiUnavailable(),
        groq_api_key=SecretStr("test-groq-key"),
        groq_fallback_enabled=False,
    )
    assert interpreter.is_configured is False


class _GeminiPrimaryAndLiteFailed:
    """Represent the Gemini interpreter after its primary and Lite model both fail."""

    is_configured = True
    last_model_used = None
    last_fallback_used = False

    async def analyze_market(self, snapshot):
        from sanny_crypto.intelligence.gemini import GeminiInterpretationError

        raise GeminiInterpretationError(
            "Both Gemini models failed.",
            provider_error_type="ServerError",
            http_status_code=503,
        )


async def test_openrouter_fallback_is_used_after_gemini_primary_and_lite_fail():
    interpreter = MultiProviderMarketInterpreter(
        gemini_interpreter=_GeminiPrimaryAndLiteFailed(),
        openrouter_api_key=SecretStr("test-openrouter-key"),
        http_client_factory=_HttpClient,
    )

    result = await interpreter.analyze_market({"pair": "btc_jpy"})

    assert result.market_bias == "bullish"
    assert interpreter.last_provider_used == "openrouter"
    assert interpreter.last_model_used == "openrouter:openrouter/free"
    assert interpreter.last_fallback_used is True
    assert interpreter.last_provider_errors == [
        {
            "provider": "gemini",
            "error_type": "GeminiInterpretationError",
            "http_status_code": 503,
        }
    ]

class _GeminiPrimaryLiteFallbackSucceeded:
    is_configured = True
    model = "gemini-3.8-flash"
    last_model_used = "gemini-3.5-flash-lite"
    last_fallback_used = True
    last_provider_errors = [
        {
            "provider": "gemini",
            "model": "gemini-3.8-flash",
            "error_type": "ClientError",
            "http_status_code": 429,
            "failure_category": "daily_quota_exhausted",
            "quota_id": "GenerateRequestsPerDayPerModel-FreeTier",
            "quota_metric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
            "quota_value": 20,
        }
    ]

    async def analyze_market(self, snapshot):
        return GeminiPrimaryMarketAnalysis.model_validate_json(_valid_json())


async def test_successful_gemini_lite_fallback_preserves_primary_failure_diagnostics():
    gemini = _GeminiPrimaryLiteFallbackSucceeded()
    interpreter = MultiProviderMarketInterpreter(gemini_interpreter=gemini)

    result = await interpreter.analyze_market({"pair": "btc_jpy"})

    assert result.market_bias == "bullish"
    assert interpreter.last_provider_used == "gemini"
    assert interpreter.last_model_used == "gemini-3.5-flash-lite"
    assert interpreter.last_fallback_used is True
    assert interpreter.last_provider_errors == gemini.last_provider_errors

class _ResponseWithBody(_Response):
    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


class _BodyHttpClient(_HttpClient):
    body = None

    async def post(self, url, *, headers, json):
        assert url.endswith("/chat/completions")
        assert headers["Authorization"].startswith("Bearer test-")
        return _ResponseWithBody(self.body)


async def test_openrouter_accepts_text_parts_in_openai_compatible_content_arrays():
    class ContentPartsClient(_BodyHttpClient):
        body = {
            "choices": [{
                "message": {
                    "content": [{"type": "text", "text": _valid_json()}],
                },
                "finish_reason": "stop",
            }]
        }

    interpreter = MultiProviderMarketInterpreter(
        gemini_interpreter=_GeminiPrimaryAndLiteFailed(),
        openrouter_api_key=SecretStr("test-openrouter-key"),
        http_client_factory=ContentPartsClient,
    )

    result = await interpreter.analyze_market({"pair": "btc_jpy"})

    assert result.market_bias == "bullish"
    assert interpreter.last_provider_used == "openrouter"


async def test_openrouter_empty_content_is_recorded_with_safe_failure_code():
    class EmptyContentClient(_BodyHttpClient):
        body = {
            "choices": [{
                "message": {"content": []},
                "finish_reason": "content_filter",
            }]
        }

    interpreter = MultiProviderMarketInterpreter(
        gemini_interpreter=_GeminiPrimaryAndLiteFailed(),
        openrouter_api_key=SecretStr("test-openrouter-key"),
        http_client_factory=EmptyContentClient,
    )

    with pytest.raises(GeminiInterpretationError):
        await interpreter.analyze_market({"pair": "btc_jpy"})

    openrouter_error = interpreter.last_provider_errors[-1]
    assert openrouter_error["provider"] == "openrouter"
    assert openrouter_error["failure_code"] == "empty_content"
    assert openrouter_error["content_type"] == "list"
    assert openrouter_error["finish_reason"] == "content_filter"
