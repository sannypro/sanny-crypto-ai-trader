import asyncio

from fastapi.testclient import TestClient

from sanny_crypto.main import app


def test_market_data_status_and_event_list_routes():
    with TestClient(app) as client:
        status = client.get("/api/v1/market-data/status")
        assert status.status_code == 200
        assert status.json()["exchange"] == "bitbank"
        assert status.json()["stream_enabled"] is False
        assert status.json()["history_cache"]["ttl_seconds"] == 8
        assert status.json()["history_cache"]["max_entries"] == 32

        events = client.get("/api/v1/market-data/events?limit=10&pair=not_a_real_pair")
        assert events.status_code == 200
        assert events.json() == []



def test_market_wide_readiness_reports_scanner_and_candle_blockers():
    from decimal import Decimal

    from sanny_crypto.scanner.models import (
        MarketCandidate,
        MarketScannerResponse,
        ScannerFilters,
    )

    class FakeCatalog:
        async def get_pairs(self):
            return []

        async def get_statuses(self):
            return []

    class FakeMarketClient:
        async def get_tickers(self, quote_currency=None):
            return []

    class FakeScanner:
        def scan(self, pairs, statuses, tickers, *, quote_currency, limit, now_ms):
            candidates = [
                MarketCandidate(
                    pair="btc_jpy", base_asset="BTC", quote_asset="JPY",
                    enabled=True, minimum_order_amount=Decimal("0.0001"),
                    state="eligible", rank=1,
                ),
                MarketCandidate(
                    pair="eth_jpy", base_asset="ETH", quote_asset="JPY",
                    enabled=True, minimum_order_amount=Decimal("0.001"),
                    state="eligible", rank=2,
                ),
                MarketCandidate(
                    pair="small_jpy", base_asset="SMALL", quote_asset="JPY",
                    enabled=True, minimum_order_amount=Decimal("1"),
                    state="rejected", rejection_reasons=["turnover_below_minimum"],
                ),
            ]
            return MarketScannerResponse(
                generated_at_ms=now_ms, quote_currency="JPY",
                universe_count=3, ticker_count=2, eligible_count=2,
                rejected_count=1,
                filters=ScannerFilters(
                    quote_currency="JPY",
                    minimum_turnover_24h_jpy=Decimal("5000000"),
                    maximum_spread_bps=Decimal("30"),
                    maximum_ticker_age_seconds=90,
                ),
                candidates=candidates[:limit],
            )

    class FakeBacktestService:
        def __init__(self):
            self.active_reads = 0
            self.max_active_reads = 0

        async def load_frames(self, pair, *, limit, now_ms):
            self.active_reads += 1
            self.max_active_reads = max(self.max_active_reads, self.active_reads)
            try:
                await asyncio.sleep(0.01)
                return {"1min": [], "5min": [], "15min": []}
            finally:
                self.active_reads -= 1

    with TestClient(app) as client:
        client.app.state.bitbank_catalog_client = FakeCatalog()
        client.app.state.bitbank_public_client = FakeMarketClient()
        client.app.state.market_scanner_engine = FakeScanner()
        backtest_service = FakeBacktestService()
        client.app.state.backtest_service = backtest_service
        assert client.app.state.settings.market_data_api_readiness_concurrency == 1
        response = client.get("/api/v1/market-data/readiness/market-wide")

    assert response.status_code == 200
    body = response.json()
    assert body["universe_count"] == 3
    assert body["scanner_eligible_count"] == 2
    assert body["scanner_rejected_count"] == 1
    assert body["data_ready_count"] == 0
    assert body["candidates"][0]["data_readiness"]["status"] == "insufficient_data"
    assert body["candidates"][0]["data_readiness"]["readiness_code"] == "PENDING_DATA"
    assert body["candidates"][2]["scanner_candidate"]["rejection_reasons"] == [
        "turnover_below_minimum"
    ]
    assert backtest_service.max_active_reads == 1


def test_supabase_cron_backfill_hmac_accepts_only_fresh_fixed_payload():
    import hashlib
    import hmac
    import time

    from sanny_crypto.api.market_data import verify_supabase_cron_backfill_request

    secret = "test-backfill-secret-" + ("x" * 32)
    timestamp = str(int(time.time()))
    body = b'{"source": "supabase-cron"}'
    signed_message = timestamp.encode() + b"." + body
    signature = hmac.new(
        secret.encode(), signed_message, hashlib.sha256
    ).hexdigest()

    assert verify_supabase_cron_backfill_request(
        timestamp, signature, body, secret
    )
    assert not verify_supabase_cron_backfill_request(
        str(int(timestamp) - 301), signature, body, secret
    )
    assert not verify_supabase_cron_backfill_request(
        timestamp, signature, b'{"source": "github-actions"}', secret
    )
    assert not verify_supabase_cron_backfill_request(
        timestamp, "0" * 64, body, secret
    )


def test_signed_supabase_cron_can_trigger_bounded_backfill_cycle():
    import hashlib
    import hmac
    import time

    from pydantic import SecretStr

    class FakeBackfillWorker:
        max_tasks_per_cycle = 4

        async def run_cycle(self):
            await asyncio.sleep(0)
            return {
                "tasks_attempted": 1,
                "tasks_completed": 1,
                "tasks_failed": 0,
                "tasks_deferred": 0,
                "pending_tasks_before_cycle": 3,
                "never_attempted_tasks": 1,
                "retry_eligible_tasks": 1,
                "retry_not_yet_claimable_tasks": 1,
                "oldest_pending_task_historical_age_ms": 123456,
                "oldest_pending_task_key": "candle-bf-btc-jpy-20261203-1min",
                "pending_task_key_sample": [
                    "candle-bf-btc-jpy-20261203-1min",
                    "candle-bf-eth-jpy-20261203-5min",
                ],
            }

    secret = "test-backfill-secret-" + ("x" * 32)
    body = b'{"source": "supabase-cron"}'
    timestamp = str(int(time.time()))
    signature = hmac.new(
        secret.encode(),
        timestamp.encode() + b"." + body,
        hashlib.sha256,
    ).hexdigest()

    with TestClient(app) as client:
        client.app.state.settings.backfill_github_actions_mode = False
        client.app.state.settings.backfill_admin_token = SecretStr(secret)
        client.app.state.market_data_backfill_worker = FakeBackfillWorker()
        client.app.state.market_data_backfill_cycle_task = None
        response = client.post(
            "/api/v1/market-data/backfill/cycle",
            content=body,
            headers={
                "Content-Type": "application/json",
                "X-Backfill-Timestamp": timestamp,
                "X-Backfill-Signature": signature,
            },
        )
        status_response = client.get("/api/v1/market-data/backfill/cycle/status")

    assert status_response.status_code == 200
    assert status_response.json()["trigger_source"] == "supabase-cron"
    assert status_response.json()["cycle_id"] == response.json()["cycle_id"]
    assert status_response.json()["summary"]["pending_tasks_before_cycle"] == 3
    assert status_response.json()["summary"]["retry_eligible_tasks"] == 1
    assert status_response.json()["summary"]["retry_not_yet_claimable_tasks"] == 1
    assert status_response.json()["summary"]["oldest_pending_task_key"] == (
        "candle-bf-btc-jpy-20261203-1min"
    )
    assert len(status_response.json()["summary"]["pending_task_key_sample"]) == 2
    assert response.status_code == 202
    assert response.json()["status"] == "accepted"
    assert response.json()["trigger_source"] == "supabase-cron"
    assert response.json()["run_id"] == f"supabase-cron:{timestamp}"
    assert response.json()["max_tasks_per_cycle"] == 4


def test_github_actions_backfill_verification_accepts_workflow_path_with_ref(monkeypatch):
    from sanny_crypto.api import market_data

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "id": 47717518081,
                "repository": {"full_name": "sannypro/sanny-crypto-ai-trader"},
                "path": ".github/workflows/market-data-backfill.yml@refs/heads/main",
                "event": "schedule",
                "status": "in_progress",
                "head_branch": "main",
            }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url, headers):
            assert url.endswith("/actions/runs/47717518081")
            assert headers["Authorization"] == "Bearer " + ("t" * 40)
            return FakeResponse()

    monkeypatch.setattr(
        market_data.httpx, "AsyncClient", lambda timeout: FakeClient()
    )
    assert asyncio.run(
        market_data.verify_github_actions_backfill_run(
            "47717518081", "t" * 40
        )
    )


def test_market_wide_readiness_prefers_compact_summary_without_loading_frames():
    from decimal import Decimal

    from sanny_crypto.scanner.models import (
        MarketCandidate,
        MarketScannerResponse,
        ScannerFilters,
    )

    class FakeCatalog:
        async def get_pairs(self):
            return []

        async def get_statuses(self):
            return []

    class FakeMarketClient:
        async def get_tickers(self, quote_currency=None):
            return []

    class FakeScanner:
        def scan(self, pairs, statuses, tickers, *, quote_currency, limit, now_ms):
            candidate = MarketCandidate(
                pair="btc_jpy", base_asset="BTC", quote_asset="JPY",
                enabled=True, minimum_order_amount=Decimal("0.0001"),
                state="eligible", rank=1,
            )
            return MarketScannerResponse(
                generated_at_ms=now_ms, quote_currency="JPY",
                universe_count=1, ticker_count=1, eligible_count=1,
                rejected_count=0,
                filters=ScannerFilters(
                    quote_currency="JPY",
                    minimum_turnover_24h_jpy=Decimal("5000000"),
                    maximum_spread_bps=Decimal("30"),
                    maximum_ticker_age_seconds=90,
                ),
                candidates=[candidate],
            )

    class FakeBacktestService:
        def __init__(self):
            self.summary_calls = []
            self.frame_calls = 0

        async def get_readiness_summary(self, pair, *, now_ms, required_counts):
            self.summary_calls.append((pair, now_ms, required_counts))
            return {}

        async def load_frames(self, pair, *, limit, now_ms):
            self.frame_calls += 1
            raise AssertionError("compact summary path must not load candle frames")

    with TestClient(app) as client:
        client.app.state.bitbank_catalog_client = FakeCatalog()
        client.app.state.bitbank_public_client = FakeMarketClient()
        client.app.state.market_scanner_engine = FakeScanner()
        backtest_service = FakeBacktestService()
        client.app.state.backtest_service = backtest_service
        response = client.get("/api/v1/market-data/readiness/market-wide")

    assert response.status_code == 200
    body = response.json()
    assert body["scanner_eligible_count"] == 1
    assert body["candidates"][0]["data_readiness"]["status"] == "insufficient_data"
    assert len(backtest_service.summary_calls) == 1
    pair, generated_at_ms, required_counts = backtest_service.summary_calls[0]
    assert pair == "btc_jpy"
    assert generated_at_ms > 0
    assert required_counts == {"1min": 9600, "5min": 1920, "15min": 640}
    assert backtest_service.frame_calls == 0
