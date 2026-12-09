import gzip
import hashlib
import io
import json
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from sanny_crypto.api import archive as archive_api
from sanny_crypto.archive.r2 import (
    R2ConfigurationError,
    R2ObjectStore,
    R2VerificationError,
    create_r2_archive_store,
    export_historical_candle_partition_page,
    build_archive_batch,
)
from sanny_crypto.config import Settings
from sanny_crypto.market_data.models import NormalizedMarketEvent


def _candle(pair="btc_jpy", interval="1min", timestamp=1_800_000_000_000, received=None):
    received = timestamp + 10 if received is None else received
    event_id = hashlib.sha256(
        f"{pair}|{interval}|{timestamp}|{received}".encode("utf-8")
    ).hexdigest()
    return NormalizedMarketEvent(
        event_id=event_id,
        exchange="bitbank",
        pair=pair,
        event_type="candle",
        source="rest_historical",
        event_timestamp_ms=timestamp,
        received_at_ms=received,
        payload={
            "pair": pair,
            "interval": interval,
            "open": "100",
            "high": "101",
            "low": "99",
            "close": "100.5",
            "volume": "20",
            "timestamp": timestamp,
            "is_closed": True,
        },
    )


def test_r2_is_disabled_and_credentials_are_optional_by_default():
    settings = Settings(_env_file=None)
    assert settings.r2_archive_enabled is False
    assert settings.r2_bucket_name is None
    assert settings.r2_effective_endpoint_url is None
    assert settings.r2_export_page_size == 500


def test_r2_enabled_requires_complete_non_empty_configuration():
    with pytest.raises(ValueError, match="R2 archive is enabled"):
        Settings(_env_file=None, r2_archive_enabled=True)


def test_r2_endpoint_is_derived_from_account_id_when_not_overridden():
    settings = Settings(_env_file=None, r2_account_id="abc123")
    assert settings.r2_effective_endpoint_url == "https://abc123.r2.cloudflarestorage.com"


def test_export_store_factory_refuses_to_create_client_while_archive_is_disabled():
    with pytest.raises(R2ConfigurationError, match="disabled"):
        create_r2_archive_store(Settings(_env_file=None))


def test_archive_batch_is_canonical_content_addressed_and_preserves_revisions():
    first = _candle(timestamp=1_800_000_000_000, received=1_800_000_000_020)
    older_revision = _candle(timestamp=1_800_000_000_000, received=1_800_000_000_010)
    later = _candle(timestamp=1_800_000_060_000, received=1_800_000_060_010)
    exported_at = datetime(2026, 12, 9, tzinfo=timezone.utc)

    one = build_archive_batch(
        [later, first, older_revision],
        prefix="market-events/v1",
        exported_at=exported_at,
    )
    two = build_archive_batch(
        [older_revision, first, later],
        prefix="market-events/v1",
        exported_at=exported_at,
    )

    assert one.object_key == two.object_key
    assert one.compressed_body == two.compressed_body
    assert one.manifest_body == two.manifest_body
    assert one.row_count == 3
    assert one.sha256 == hashlib.sha256(one.compressed_body).hexdigest()
    rows = [json.loads(line) for line in gzip.decompress(one.compressed_body).decode().splitlines()]
    assert [row["received_at_ms"] for row in rows] == [
        1_800_000_000_010,
        1_800_000_000_020,
        1_800_000_060_010,
    ]
    manifest = json.loads(one.manifest_body)
    assert manifest["row_count"] == 3
    assert manifest["sha256"] == one.sha256
    assert manifest["object_key"] == one.object_key
    assert manifest["partition"]["event_date_utc"] == "2027-01-15"


def test_archive_batch_rejects_mixed_partition_and_wrong_source():
    with pytest.raises(ValueError, match="exactly one UTC event date"):
        build_archive_batch([
            _candle(timestamp=1_800_000_000_000),
            _candle(timestamp=1_800_086_400_000),
        ])
    wrong = _candle()
    wrong = wrong.model_copy(update={"source": "aggregated_trade"})
    with pytest.raises(ValueError, match="Only rest_historical"):
        build_archive_batch([wrong])


class FakeS3Client:
    def __init__(self, *, corrupt_data_head=False, corrupt_data_readback=False):
        self.objects = {}
        self.calls = []
        self.corrupt_data_head = corrupt_data_head
        self.corrupt_data_readback = corrupt_data_readback

    def put_object(self, **kwargs):
        self.calls.append(("put", kwargs["Key"]))
        self.objects[kwargs["Key"]] = {
            "Body": kwargs["Body"],
            "Metadata": kwargs["Metadata"],
        }
        return {}

    def head_object(self, *, Bucket, Key):
        self.calls.append(("head", Key))
        item = self.objects[Key]
        length = len(item["Body"])
        if self.corrupt_data_head and Key.endswith(".jsonl.gz"):
            length += 1
        return {"ContentLength": length, "Metadata": item["Metadata"]}

    def get_object(self, *, Bucket, Key):
        self.calls.append(("get", Key))
        body = self.objects[Key]["Body"]
        if self.corrupt_data_readback and Key.endswith(".jsonl.gz"):
            body = body + b"corrupt"
        return {"Body": io.BytesIO(body)}


def test_r2_uploader_verifies_data_before_manifest_and_is_non_destructive():
    batch = build_archive_batch([_candle()])
    client = FakeS3Client()
    result = R2ObjectStore(client, "archive-bucket").upload_batch(batch)

    assert result["status"] == "verified"
    assert client.calls == [
        ("put", batch.object_key),
        ("head", batch.object_key),
        ("get", batch.object_key),
        ("put", batch.manifest_key),
        ("head", batch.manifest_key),
        ("get", batch.manifest_key),
    ]
    assert not any(call[0] == "delete" for call in client.calls)


def test_r2_uploader_does_not_publish_manifest_when_data_verification_fails():
    batch = build_archive_batch([_candle()])
    client = FakeS3Client(corrupt_data_head=True)
    with pytest.raises(R2VerificationError):
        R2ObjectStore(client, "archive-bucket").upload_batch(batch)
    assert client.calls == [("put", batch.object_key), ("head", batch.object_key)]


def test_r2_uploader_does_not_publish_manifest_when_readback_hash_mismatches():
    batch = build_archive_batch([_candle()])
    client = FakeS3Client(corrupt_data_readback=True)
    with pytest.raises(R2VerificationError, match="SHA-256 read-back"):
        R2ObjectStore(client, "archive-bucket").upload_batch(batch)
    assert client.calls == [
        ("put", batch.object_key),
        ("head", batch.object_key),
        ("get", batch.object_key),
    ]


def test_r2_probe_endpoint_requires_operator_auth_and_returns_no_credentials(monkeypatch):
    token = "archive-probe-test-token-that-is-long-enough"
    app = FastAPI()
    app.include_router(archive_api.router, prefix="/api/v1")
    app.state.settings = Settings(
        _env_file=None,
        backfill_admin_token=SecretStr(token),
        r2_bucket_name="archive-bucket",
    )
    monkeypatch.setattr(
        archive_api,
        "probe_r2_bucket",
        lambda settings: {
            "status": "ok",
            "bucket": "archive-bucket",
            "operation": "ListObjectsV2",
            "accessible": True,
            "has_objects": False,
        },
    )
    client = TestClient(app)

    assert client.post("/api/v1/archive/r2/probe").status_code == 401
    response = client.post(
        "/api/v1/archive/r2/probe",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "status": "ok",
        "bucket": "archive-bucket",
        "operation": "ListObjectsV2",
        "accessible": True,
        "has_objects": False,
    }
    assert "secret_access_key" not in response.text.lower()



@pytest.mark.asyncio
async def test_export_helper_requires_enable_gate_and_passes_a_single_utc_partition_page():
    settings = Settings(
        _env_file=None,
        r2_archive_enabled=True,
        r2_account_id="account123",
        r2_access_key_id=SecretStr("access-key"),
        r2_secret_access_key=SecretStr("secret-key"),
        r2_bucket_name="archive-bucket",
        r2_endpoint_url="https://account123.r2.cloudflarestorage.com",
        r2_export_page_size=1,
    )
    event = _candle()
    class FakeRepository:
        def __init__(self):
            self.kwargs = None

        async def list_historical_candle_archive_page(self, **kwargs):
            self.kwargs = kwargs
            return [event]

    class FakeStore:
        def __init__(self):
            self.batch = None

        def upload_batch(self, batch):
            self.batch = batch
            return {"status": "verified", "object_key": batch.object_key}

    repository = FakeRepository()
    store = FakeStore()
    result = await export_historical_candle_partition_page(
        settings,
        repository,
        event_date_utc="2027-01-15",
        pair="BTC_JPY",
        interval="1min",
        store=store,
    )

    assert repository.kwargs["pair"] == "btc_jpy"
    assert repository.kwargs["interval"] == "1min"
    assert repository.kwargs["start_timestamp_ms"] == 1_800_000_000_000 - 8 * 60 * 60 * 1000
    assert repository.kwargs["end_timestamp_ms"] - repository.kwargs["start_timestamp_ms"] == 86_400_000
    assert repository.kwargs["limit"] == 1
    assert store.batch is not None
    assert result["status"] == "verified"
    assert result["next_cursor"]["event_timestamp_ms"] == event.event_timestamp_ms


@pytest.mark.asyncio
async def test_export_helper_returns_empty_without_creating_or_calling_an_object_store():
    settings = Settings(
        _env_file=None,
        r2_archive_enabled=True,
        r2_account_id="account123",
        r2_access_key_id=SecretStr("access-key"),
        r2_secret_access_key=SecretStr("secret-key"),
        r2_bucket_name="archive-bucket",
        r2_endpoint_url="https://account123.r2.cloudflarestorage.com",
    )
    class EmptyRepository:
        async def list_historical_candle_archive_page(self, **kwargs):
            return []

    result = await export_historical_candle_partition_page(
        settings,
        EmptyRepository(),
        event_date_utc="2027-01-15",
        pair="btc_jpy",
        interval="1min",
    )
    assert result == {"status": "empty", "row_count": 0, "next_cursor": None}


def test_r2_config_prefix_rejects_parent_path_segments():
    with pytest.raises(ValueError, match="R2_PREFIX"):
        Settings(_env_file=None, r2_prefix="market-events/../other")


def test_r2_batch_rejects_payload_partition_mismatch():
    item = _candle()
    invalid = item.model_copy(update={
        "payload": {**item.payload, "pair": "eth_jpy"},
    })
    with pytest.raises(ValueError, match="outside its declared partition"):
        build_archive_batch([invalid])

def test_r2_archive_inventory_is_authenticated_and_never_contacts_r2():
    token = "archive-inventory-test-token-long-enough"
    app = FastAPI()
    app.include_router(archive_api.router, prefix="/api/v1")
    app.state.settings = Settings(
        _env_file=None,
        backfill_admin_token=SecretStr(token),
    )

    class FakeRepository:
        def __init__(self):
            self.kwargs = None

        async def list_historical_candle_archive_inventory(self, **kwargs):
            self.kwargs = kwargs
            return [
                {
                    "pair": "btc_jpy",
                    "interval": "1min",
                    "event_date_utc": "2026-12-01",
                    "source_row_count": 12,
                    "payload_text_bytes_estimate": 2400,
                }
            ]

    repository = FakeRepository()
    app.state.market_event_repository = repository
    client = TestClient(app)

    unauthenticated = client.get(
        "/api/v1/archive/r2/inventory",
        params={
            "start_date_utc": "2026-12-01",
            "end_date_utc_exclusive": "2026-12-02",
        },
    )
    assert unauthenticated.status_code == 401

    response = client.get(
        "/api/v1/archive/r2/inventory",
        params={
            "start_date_utc": "2026-12-01",
            "end_date_utc_exclusive": "2026-12-02",
            "pair": "BTC_JPY",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "dry_run"
    assert response.json()["r2_contacted"] is False
    assert response.json()["source_row_count"] == 12
    assert repository.kwargs["pair"] == "BTC_JPY"


def test_r2_archive_inventory_rejects_more_than_31_days():
    token = "archive-inventory-test-token-long-enough"
    app = FastAPI()
    app.include_router(archive_api.router, prefix="/api/v1")
    app.state.settings = Settings(
        _env_file=None,
        backfill_admin_token=SecretStr(token),
    )
    client = TestClient(app)
    response = client.get(
        "/api/v1/archive/r2/inventory",
        params={
            "start_date_utc": "2026-12-01",
            "end_date_utc_exclusive": "2027-01-02",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 422

