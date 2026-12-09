"""Authenticated, non-mutating Cloudflare R2 connection diagnostics."""

import asyncio
import hmac
import logging

from fastapi import APIRouter, Header, HTTPException, Request

from sanny_crypto.archive.r2 import probe_r2_bucket

router = APIRouter(prefix="/archive", tags=["archive"])
LOGGER = logging.getLogger("uvicorn.error")


@router.post("/r2/probe")
async def probe_r2_connection(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    """Verify R2 object-list access without uploading, deleting, or changing data."""
    settings = request.app.state.settings
    expected = (
        settings.backfill_admin_token.get_secret_value()
        if settings.backfill_admin_token else ""
    )
    if not expected:
        raise HTTPException(status_code=503, detail="archive_probe_auth_not_configured")
    supplied = ""
    if authorization and authorization.startswith("Bearer "):
        supplied = authorization[7:].strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="unauthorized")

    try:
        result = await asyncio.to_thread(probe_r2_bucket, settings)
    except Exception as exc:
        # Never return SDK exception text: some SDK errors can include request metadata.
        LOGGER.warning("R2 bucket probe failed: error_type=%s", type(exc).__name__)
        raise HTTPException(status_code=502, detail="r2_connection_failed") from exc
    return result
