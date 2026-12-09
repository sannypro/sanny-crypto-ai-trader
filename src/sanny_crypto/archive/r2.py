"""Cloudflare R2 archive primitives; no automatic export is started by this module."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any

from sanny_crypto.market_data.models import NormalizedMarketEvent


class R2ArchiveError(RuntimeError):
    """Base error for R2 archive operations."""


class R2ConfigurationError(R2ArchiveError):
    """Raised when R2 connection configuration is incomplete."""


class R2VerificationError(R2ArchiveError):
    """Raised when R2 does not persist the exact bytes that were uploaded."""


@dataclass(frozen=True)
class ArchiveBatch:
    object_key: str
    manifest_key: str
    compressed_body: bytes
    manifest_body: bytes
    sha256: str
    row_count: int
    uncompressed_bytes: int
    event_date: str
    pair: str
    interval: str
    exchange: str


def _safe_prefix(prefix: str) -> str:
    normalized = prefix.strip("/")
    if not normalized:
        return ""
    parts = normalized.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        raise ValueError("R2 prefix contains an unsafe path segment.")
    return normalized


def build_archive_batch(
    events: list[NormalizedMarketEvent],
    *,
    prefix: str = "market-events/v1",
    exported_at: datetime | None = None,
) -> ArchiveBatch:
    """Build a content-addressed gzip JSONL batch and its integrity manifest."""
    if not events:
        raise ValueError("Cannot build an archive batch from an empty page.")
    ordered = sorted(
        events,
        key=lambda item: (
            item.pair.strip().lower(),
            str(item.payload.get("interval", "")),
            int(item.event_timestamp_ms),
            int(item.received_at_ms),
            item.event_id,
        ),
    )
    first = ordered[0]
    pair = first.pair.strip().lower()
    interval = str(first.payload.get("interval", ""))
    exchange = first.exchange.strip().lower()
    if first.event_type != "candle" or first.source != "rest_historical":
        raise ValueError("Only rest_historical candle events can be archived in this batch.")
    if interval not in {"1min", "5min", "15min"}:
        raise ValueError("Archive interval is unsupported.")
    event_dates = {
        datetime.fromtimestamp(item.event_timestamp_ms / 1000, tz=timezone.utc).date().isoformat()
        for item in ordered
    }
    if len(event_dates) != 1:
        raise ValueError("An archive batch must contain exactly one UTC event date.")
    for item in ordered:
        if (
            item.event_type != "candle"
            or item.source != "rest_historical"
            or item.exchange.strip().lower() != exchange
            or item.pair.strip().lower() != pair
            or item.payload.get("interval") != interval
            or int(item.payload.get("timestamp", -1)) != item.event_timestamp_ms
            or item.payload.get("pair") != pair
        ):
            raise ValueError("Archive batch contains a row outside its declared partition.")

    lines = [
        json.dumps(
            item.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        for item in ordered
    ]
    uncompressed_body = ("\n".join(lines) + "\n").encode("utf-8")
    compressed_body = gzip.compress(uncompressed_body, compresslevel=6, mtime=0)
    digest = hashlib.sha256(compressed_body).hexdigest()
    event_date = next(iter(event_dates))
    base = "/".join(
        part for part in (
            _safe_prefix(prefix),
            f"exchange={exchange}",
            f"event_date={event_date}",
            f"interval={interval}",
            f"pair={pair}",
        ) if part
    )
    object_key = f"{base}/batch={digest}.jsonl.gz"
    manifest_key = f"{base}/batch={digest}.manifest.json"
    exported_at = exported_at or datetime.now(timezone.utc)
    manifest = {
        "manifest_schema_version": 1,
        "exporter_version": "0.1.0",
        "source_table": "public.market_events",
        "source_filter": {
            "exchange": exchange,
            "event_type": "candle",
            "source": "rest_historical",
        },
        "partition": {
            "event_date_utc": event_date,
            "pair": pair,
            "interval": interval,
        },
        "row_count": len(ordered),
        "min_event_timestamp_ms": min(item.event_timestamp_ms for item in ordered),
        "max_event_timestamp_ms": max(item.event_timestamp_ms for item in ordered),
        "min_received_at_ms": min(item.received_at_ms for item in ordered),
        "max_received_at_ms": max(item.received_at_ms for item in ordered),
        "uncompressed_bytes": len(uncompressed_body),
        "compressed_bytes": len(compressed_body),
        "sha256": digest,
        "object_key": object_key,
        "content_type": "application/x-ndjson",
        "content_encoding": "gzip",
        "exported_at_utc": exported_at.astimezone(timezone.utc).isoformat(),
    }
    manifest_body = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return ArchiveBatch(
        object_key=object_key,
        manifest_key=manifest_key,
        compressed_body=compressed_body,
        manifest_body=manifest_body,
        sha256=digest,
        row_count=len(ordered),
        uncompressed_bytes=len(uncompressed_body),
        event_date=event_date,
        pair=pair,
        interval=interval,
        exchange=exchange,
    )


def create_r2_s3_client(settings, *, allow_probe: bool = False):
    """Create an AWS SDK S3 client for Cloudflare R2 without exposing credentials.

    Object export clients are fail-closed while R2_ARCHIVE_ENABLED is false.
    A read-only connection probe may explicitly bypass that export gate.
    """
    if not settings.r2_archive_enabled and not allow_probe:
        raise R2ConfigurationError("R2 archive export is disabled.")
    access_key = (
        settings.r2_access_key_id.get_secret_value()
        if settings.r2_access_key_id else ""
    )
    secret_key = (
        settings.r2_secret_access_key.get_secret_value()
        if settings.r2_secret_access_key else ""
    )
    endpoint = settings.r2_effective_endpoint_url
    if not all((settings.r2_account_id, access_key, secret_key, settings.r2_bucket_name, endpoint)):
        raise R2ConfigurationError("R2 account, bucket, endpoint, or credentials are missing.")
    if not endpoint.startswith("https://"):
        raise R2ConfigurationError("R2 endpoint must use HTTPS.")
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise R2ConfigurationError("The boto3 dependency is not installed.") from exc
    return boto3.client(
        "s3",
        endpoint_url=endpoint.rstrip("/"),
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="auto",
        config=Config(
            signature_version="s3v4",
            retries={"max_attempts": 3, "mode": "standard"},
            connect_timeout=5,
            read_timeout=20,
        ),
    )


class R2ObjectStore:
    """Small S3-compatible adapter with explicit object read-back verification."""

    def __init__(self, client, bucket_name: str):
        if not bucket_name:
            raise R2ConfigurationError("R2 bucket name is missing.")
        self.client = client
        self.bucket_name = bucket_name

    def probe_bucket_access(self) -> dict[str, Any]:
        """Read-only bucket access probe; lists at most one key and returns no object names."""
        response = self.client.list_objects_v2(Bucket=self.bucket_name, MaxKeys=1)
        return {
            "status": "ok",
            "bucket": self.bucket_name,
            "operation": "ListObjectsV2",
            "accessible": True,
            "has_objects": bool(response.get("KeyCount", 0)),
        }

    def upload_batch(self, batch: ArchiveBatch) -> dict[str, Any]:
        """Upload data, verify its exact metadata, then publish the manifest commit marker."""
        self.client.put_object(
            Bucket=self.bucket_name,
            Key=batch.object_key,
            Body=batch.compressed_body,
            ContentType="application/x-ndjson",
            ContentEncoding="gzip",
            Metadata={
                "sha256": batch.sha256,
                "row-count": str(batch.row_count),
            },
        )
        data_head = self.client.head_object(
            Bucket=self.bucket_name,
            Key=batch.object_key,
        )
        data_metadata = {
            str(key).lower(): str(value)
            for key, value in (data_head.get("Metadata") or {}).items()
        }
        if (
            int(data_head.get("ContentLength", -1)) != len(batch.compressed_body)
            or data_metadata.get("sha256") != batch.sha256
        ):
            raise R2VerificationError("Uploaded archive data object failed HEAD verification.")
        data_readback = self.client.get_object(
            Bucket=self.bucket_name,
            Key=batch.object_key,
        )
        data_stream = data_readback["Body"]
        try:
            retrieved_data = data_stream.read()
        finally:
            close = getattr(data_stream, "close", None)
            if callable(close):
                close()
        if (
            len(retrieved_data) != len(batch.compressed_body)
            or hashlib.sha256(retrieved_data).hexdigest() != batch.sha256
        ):
            raise R2VerificationError("Uploaded archive data object failed SHA-256 read-back.")

        manifest_sha = hashlib.sha256(batch.manifest_body).hexdigest()
        self.client.put_object(
            Bucket=self.bucket_name,
            Key=batch.manifest_key,
            Body=batch.manifest_body,
            ContentType="application/json",
            Metadata={"sha256": manifest_sha},
        )
        manifest_head = self.client.head_object(
            Bucket=self.bucket_name,
            Key=batch.manifest_key,
        )
        manifest_metadata = {
            str(key).lower(): str(value)
            for key, value in (manifest_head.get("Metadata") or {}).items()
        }
        if (
            int(manifest_head.get("ContentLength", -1)) != len(batch.manifest_body)
            or manifest_metadata.get("sha256") != manifest_sha
        ):
            raise R2VerificationError("Uploaded archive manifest failed HEAD verification.")
        manifest_readback = self.client.get_object(
            Bucket=self.bucket_name,
            Key=batch.manifest_key,
        )
        manifest_stream = manifest_readback["Body"]
        try:
            retrieved_manifest = manifest_stream.read()
        finally:
            close = getattr(manifest_stream, "close", None)
            if callable(close):
                close()
        if (
            len(retrieved_manifest) != len(batch.manifest_body)
            or hashlib.sha256(retrieved_manifest).hexdigest() != manifest_sha
        ):
            raise R2VerificationError("Uploaded archive manifest failed SHA-256 read-back.")
        return {
            "status": "verified",
            "bucket": self.bucket_name,
            "object_key": batch.object_key,
            "manifest_key": batch.manifest_key,
            "row_count": batch.row_count,
            "compressed_bytes": len(batch.compressed_body),
            "sha256": batch.sha256,
        }


def create_r2_archive_store(settings) -> R2ObjectStore:
    """Create an export-capable store only after the explicit archive enable gate."""
    if not settings.r2_archive_enabled:
        raise R2ConfigurationError("R2 archive export is disabled.")
    client = create_r2_s3_client(settings)
    return R2ObjectStore(client, settings.r2_bucket_name)




async def export_historical_candle_partition_page(
    settings,
    repository,
    *,
    event_date_utc: str,
    pair: str,
    interval: str,
    cursor: tuple[int, int, str] | None = None,
    store: R2ObjectStore | None = None,
) -> dict[str, Any]:
    """Export one explicitly requested, bounded UTC partition page.

    This helper is intentionally not scheduled or exposed as an HTTP write route.
    It refuses to run unless R2_ARCHIVE_ENABLED is explicitly true.
    """
    if not settings.r2_archive_enabled:
        raise R2ConfigurationError("R2 archive export is disabled.")
    try:
        partition_date = date.fromisoformat(event_date_utc)
    except (TypeError, ValueError) as exc:
        raise ValueError("Archive event date must use YYYY-MM-DD.") from exc
    if partition_date.isoformat() != event_date_utc:
        raise ValueError("Archive event date must use YYYY-MM-DD.")
    if interval not in {"1min", "5min", "15min"}:
        raise ValueError("Archive interval is unsupported.")
    normalized_pair = pair.strip().lower()
    if not normalized_pair or len(normalized_pair) > 40:
        raise ValueError("Archive pair is invalid.")

    start = datetime.combine(partition_date, time.min, tzinfo=timezone.utc)
    end = datetime.combine(
        partition_date.fromordinal(partition_date.toordinal() + 1),
        time.min,
        tzinfo=timezone.utc,
    )
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(end.timestamp() * 1000)
    events = await repository.list_historical_candle_archive_page(
        pair=normalized_pair,
        interval=interval,
        start_timestamp_ms=start_ms,
        end_timestamp_ms=end_ms,
        limit=settings.r2_export_page_size,
        cursor=cursor,
        statement_timeout_ms=settings.r2_export_statement_timeout_ms,
    )
    if not events:
        return {"status": "empty", "row_count": 0, "next_cursor": None}

    batch = build_archive_batch(events, prefix=settings.r2_prefix)
    active_store = store or create_r2_archive_store(settings)
    uploaded = await asyncio.to_thread(active_store.upload_batch, batch)
    last = events[-1]
    next_cursor = None
    if len(events) == settings.r2_export_page_size:
        next_cursor = {
            "event_timestamp_ms": last.event_timestamp_ms,
            "received_at_ms": last.received_at_ms,
            "event_id": last.event_id,
        }
    return {
        **uploaded,
        "row_count": batch.row_count,
        "next_cursor": next_cursor,
    }

def probe_r2_bucket(settings, *, client=None) -> dict[str, Any]:
    """Perform a non-mutating authenticated bucket-list check."""
    if client is None:
        client = create_r2_s3_client(settings, allow_probe=True)
    return R2ObjectStore(client, settings.r2_bucket_name).probe_bucket_access()
