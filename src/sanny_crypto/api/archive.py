"""Authenticated, non-mutating Cloudflare R2 connection diagnostics."""

import asyncio
import hmac
import logging
from datetime import date, datetime, time, timedelta, timezone

from fastapi import APIRouter, Header, HTTPException, Query, Request

from sanny_crypto.archive.r2 import probe_r2_bucket

router = APIRouter(prefix="/archive", tags=["archive"])
LOGGER = logging.getLogger("uvicorn.error")


def _require_archive_operator(request: Request, authorization: str | None) -> None:
    settings = request.app.state.settings
    expected = (
        settings.backfill_admin_token.get_secret_value()
        if settings.backfill_admin_token else ""
    )
    supplied = (
        authorization[7:].strip()
        if authorization and authorization.startswith("Bearer ")
        else ""
    )
    if not expected:
        raise HTTPException(status_code=503, detail="archive_probe_auth_not_configured")
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="unauthorized")


@router.get("/r2/inventory")
async def preview_r2_archive_inventory(
    request: Request,
    start_date_utc: date = Query(...),
    end_date_utc_exclusive: date = Query(...),
    pair: str | None = Query(default=None, min_length=3, max_length=40),
    limit: int = Query(default=1000, ge=1, le=1000),
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    """Preview eligible archive partitions from Supabase without contacting R2."""
    _require_archive_operator(request, authorization)
    if end_date_utc_exclusive <= start_date_utc:
        raise HTTPException(status_code=422, detail="invalid_date_range")
    if end_date_utc_exclusive - start_date_utc > timedelta(days=31):
        raise HTTPException(status_code=422, detail="date_range_exceeds_31_days")
    start = datetime.combine(start_date_utc, time.min, tzinfo=timezone.utc)
    end = datetime.combine(
        end_date_utc_exclusive, time.min, tzinfo=timezone.utc
    )
    repository = getattr(request.app.state, "market_event_repository", None)
    if repository is None:
        raise HTTPException(status_code=503, detail="market_event_repository_unavailable")
    try:
        partitions = await repository.list_historical_candle_archive_inventory(
            start_timestamp_ms=int(start.timestamp() * 1000),
            end_timestamp_ms=int(end.timestamp() * 1000),
            pair=pair,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="invalid_inventory_request") from exc
    except Exception as exc:
        LOGGER.warning(
            "R2 archive dry-run inventory failed: error_type=%s",
            type(exc).__name__,
        )
        raise HTTPException(status_code=503, detail="archive_inventory_unavailable") from exc
    return {
        "status": "dry_run",
        "r2_contacted": False,
        "source": "public.market_events",
        "scope": {
            "exchange": "bitbank",
            "event_type": "candle",
            "source": "rest_historical",
            "start_date_utc": start_date_utc.isoformat(),
            "end_date_utc_exclusive": end_date_utc_exclusive.isoformat(),
            "pair": pair.strip().lower() if pair else None,
        },
        "partition_count": len(partitions),
        "source_row_count": sum(item["source_row_count"] for item in partitions),
        "payload_text_bytes_estimate": sum(
            item["payload_text_bytes_estimate"] for item in partitions
        ),
        "partitions": partitions,
    }


@router.post("/r2/probe")
async def probe_r2_connection(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    """Verify R2 object-list access without uploading, deleting, or changing data."""
    _require_archive_operator(request, authorization)
    settings = request.app.state.settings

    try:
        result = await asyncio.to_thread(probe_r2_bucket, settings)
    except Exception as exc:
        # Never return SDK exception text: some SDK errors can include request metadata.
        LOGGER.warning("R2 bucket probe failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="r2_connection_failed") from exc
    return result
