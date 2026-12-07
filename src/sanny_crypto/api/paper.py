"""Read-only paper account and virtual-ledger inspection endpoints."""

import asyncio
import hashlib
import hmac
import secrets
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from sanny_crypto.exchange.bitbank.catalog import BitbankCatalogError
from sanny_crypto.exchange.bitbank.client import BitbankAPIError

from sanny_crypto.paper.models import (
    PaperEntryRequest,
    PaperExecutionOutcome,
    PaperManageResponse,
    PaperPerformanceReport,
    PaperPortfolioResponse,
    PaperSchedulerStatus,
)

router = APIRouter(prefix="/paper", tags=["paper-trading"])

DASHBOARD_SESSION_COOKIE = "paper_dashboard_session"
DASHBOARD_SESSION_SECONDS = 7 * 24 * 60 * 60
DASHBOARD_AUTH_FAILURE_LIMIT = 5
DASHBOARD_AUTH_WINDOW_SECONDS = 15 * 60
DASHBOARD_AUTH_BLOCK_SECONDS = 15 * 60


class DashboardLoginRequest(BaseModel):
    """Password submitted to create a short-lived dashboard browser session."""

    password: str = Field(min_length=12, max_length=1024)


async def _ensure_dashboard_credentials(request: Request) -> None:
    # Initialize once per application process. The privileged application DB connection
    # continues to read/write this table; Supabase Data API roles receive no table access.
    if getattr(request.app.state, "paper_dashboard_credentials_initialized", False):
        return
    engine = request.app.state.paper_ledger_repository.engine
    async with engine.begin() as connection:
        if connection.dialect.name == "postgresql":
            await connection.execute(text("""
                CREATE TABLE IF NOT EXISTS public.paper_dashboard_credentials (
                    credential_id VARCHAR(32) PRIMARY KEY,
                    password_salt VARCHAR(64) NOT NULL,
                    password_hash VARCHAR(128) NOT NULL,
                    updated_at_ms BIGINT NOT NULL
                )
            """))
            await connection.execute(text(
                "ALTER TABLE public.paper_dashboard_credentials ENABLE ROW LEVEL SECURITY"
            ))
            await connection.execute(text(
                "REVOKE ALL PRIVILEGES ON TABLE public.paper_dashboard_credentials "
                "FROM anon, authenticated, PUBLIC"
            ))
        else:
            await connection.execute(text("""
                CREATE TABLE IF NOT EXISTS paper_dashboard_credentials (
                    credential_id VARCHAR(32) PRIMARY KEY,
                    password_salt VARCHAR(64) NOT NULL,
                    password_hash VARCHAR(128) NOT NULL,
                    updated_at_ms BIGINT NOT NULL
                )
            """))
    request.app.state.paper_dashboard_credentials_initialized = True


async def _get_dashboard_credential(request: Request):
    await _ensure_dashboard_credentials(request)
    engine = request.app.state.paper_ledger_repository.engine
    async with engine.connect() as connection:
        result = await connection.execute(text("""
            SELECT password_salt, password_hash
            FROM paper_dashboard_credentials
            WHERE credential_id = 'primary'
        """))
        row = result.mappings().first()
    return dict(row) if row else None


async def _dashboard_auth_is_limited(request: Request) -> int:
    """Return remaining lockout seconds for this client, or zero when allowed."""
    state = request.app.state
    if not hasattr(state, "dashboard_auth_attempts"):
        state.dashboard_auth_attempts = {}
        state.dashboard_auth_attempts_lock = asyncio.Lock()
    client_key = request.client.host if request.client else "unknown"
    now = time.time()
    async with state.dashboard_auth_attempts_lock:
        attempt = state.dashboard_auth_attempts.get(client_key)
        if not attempt:
            return 0
        blocked_until = attempt.get("blocked_until", 0.0)
        if blocked_until > now:
            return max(1, int(blocked_until - now))
        if now - attempt.get("window_started", now) >= DASHBOARD_AUTH_WINDOW_SECONDS:
            state.dashboard_auth_attempts.pop(client_key, None)
    return 0


async def _record_dashboard_auth_failure(request: Request) -> int:
    """Record a failed bootstrap/login and return lockout seconds when threshold is reached."""
    state = request.app.state
    if not hasattr(state, "dashboard_auth_attempts"):
        state.dashboard_auth_attempts = {}
        state.dashboard_auth_attempts_lock = asyncio.Lock()
    client_key = request.client.host if request.client else "unknown"
    now = time.time()
    async with state.dashboard_auth_attempts_lock:
        attempt = state.dashboard_auth_attempts.get(client_key)
        if not attempt or now - attempt.get("window_started", now) >= DASHBOARD_AUTH_WINDOW_SECONDS:
            attempt = {"failures": 0, "window_started": now, "blocked_until": 0.0}
            state.dashboard_auth_attempts[client_key] = attempt
        attempt["failures"] += 1
        if attempt["failures"] >= DASHBOARD_AUTH_FAILURE_LIMIT:
            attempt["blocked_until"] = now + DASHBOARD_AUTH_BLOCK_SECONDS
            return DASHBOARD_AUTH_BLOCK_SECONDS
    return 0


async def _clear_dashboard_auth_failures(request: Request) -> None:
    state = request.app.state
    if not hasattr(state, "dashboard_auth_attempts"):
        return
    client_key = request.client.host if request.client else "unknown"
    async with state.dashboard_auth_attempts_lock:
        state.dashboard_auth_attempts.pop(client_key, None)


def _raise_dashboard_auth_rate_limit(retry_after: int) -> None:
    raise HTTPException(
        status_code=429,
        detail="Too many dashboard authentication attempts. Try again later.",
        headers={"Retry-After": str(retry_after)},
    )


def _password_digest(password: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 310_000
    ).hex()


def _dashboard_session_signature(password_hash: str, expires_at: int) -> str:
    message = f"paper-dashboard:{expires_at}".encode("utf-8")
    return hmac.new(password_hash.encode("ascii"), message, hashlib.sha256).hexdigest()


def _has_dashboard_session(request: Request, password_hash: str) -> bool:
    cookie = request.cookies.get(DASHBOARD_SESSION_COOKIE, "")
    try:
        expires_text, supplied_signature = cookie.split(".", 1)
        expires_at = int(expires_text)
    except (ValueError, TypeError):
        return False
    now = int(time.time())
    if expires_at <= now or expires_at > now + DASHBOARD_SESSION_SECONDS + 60:
        return False
    expected = _dashboard_session_signature(password_hash, expires_at)
    return secrets.compare_digest(supplied_signature, expected)


async def require_dashboard_auth(request: Request) -> None:
    """Protect all private paper account endpoints with the user-created password."""
    credential = await _get_dashboard_credential(request)
    if credential is None or not _has_dashboard_session(request, credential["password_hash"]):
        raise HTTPException(status_code=401, detail="Dashboard login required.")


@router.get("/auth/status")
async def dashboard_auth_status(request: Request) -> dict[str, bool]:
    return {"setup_required": await _get_dashboard_credential(request) is None}


@router.post("/auth/setup")
async def setup_dashboard_password(
    request: Request,
    payload: DashboardLoginRequest,
    response: Response,
    setup_token: str | None = Header(default=None, alias="X-Dashboard-Setup-Token"),
) -> dict[str, bool]:
    """Create the dashboard password once, only with the configured bootstrap token."""
    retry_after = await _dashboard_auth_is_limited(request)
    if retry_after:
        _raise_dashboard_auth_rate_limit(retry_after)
    credential = await _get_dashboard_credential(request)
    if credential is not None:
        retry_after = await _record_dashboard_auth_failure(request)
        if retry_after:
            _raise_dashboard_auth_rate_limit(retry_after)
        raise HTTPException(status_code=409, detail="Dashboard password is already set.")
    settings = request.app.state.settings
    configured_token = getattr(settings, "paper_dashboard_setup_token", None)
    expected_token = configured_token.get_secret_value() if configured_token is not None else ""
    if len(expected_token) < 32 or not setup_token or not secrets.compare_digest(setup_token, expected_token):
        retry_after = await _record_dashboard_auth_failure(request)
        if retry_after:
            _raise_dashboard_auth_rate_limit(retry_after)
        raise HTTPException(
            status_code=403,
            detail="First-time setup requires a valid configured bootstrap token.",
        )
    salt = secrets.token_bytes(24).hex()
    digest = _password_digest(payload.password, salt)
    engine = request.app.state.paper_ledger_repository.engine
    try:
        async with engine.begin() as connection:
            await connection.execute(text("""
                INSERT INTO paper_dashboard_credentials
                    (credential_id, password_salt, password_hash, updated_at_ms)
                VALUES ('primary', :salt, :digest, :updated)
            """), {"salt": salt, "digest": digest, "updated": int(time.time() * 1000)})
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail="Dashboard password is already set.") from exc
    await _clear_dashboard_auth_failures(request)
    expires_at = int(time.time()) + DASHBOARD_SESSION_SECONDS
    signature = _dashboard_session_signature(digest, expires_at)
    response.set_cookie(
        key=DASHBOARD_SESSION_COOKIE, value=f"{expires_at}.{signature}",
        max_age=DASHBOARD_SESSION_SECONDS, path="/",
        secure=request.url.scheme == "https", httponly=True, samesite="strict",
    )
    return {"authenticated": True, "password_created": True}


@router.post("/auth/login")
async def login_dashboard(
    request: Request, payload: DashboardLoginRequest, response: Response
) -> dict[str, bool]:
    retry_after = await _dashboard_auth_is_limited(request)
    if retry_after:
        _raise_dashboard_auth_rate_limit(retry_after)
    credential = await _get_dashboard_credential(request)
    if credential is None:
        raise HTTPException(status_code=409, detail="Create a dashboard password first.")
    supplied = _password_digest(payload.password, credential["password_salt"])
    if not secrets.compare_digest(supplied, credential["password_hash"]):
        retry_after = await _record_dashboard_auth_failure(request)
        if retry_after:
            _raise_dashboard_auth_rate_limit(retry_after)
        raise HTTPException(status_code=401, detail="Incorrect dashboard password.")
    await _clear_dashboard_auth_failures(request)
    expires_at = int(time.time()) + DASHBOARD_SESSION_SECONDS
    signature = _dashboard_session_signature(credential["password_hash"], expires_at)
    response.set_cookie(
        key=DASHBOARD_SESSION_COOKIE, value=f"{expires_at}.{signature}",
        max_age=DASHBOARD_SESSION_SECONDS, path="/",
        secure=request.url.scheme == "https", httponly=True, samesite="strict",
    )
    return {"authenticated": True}


@router.post("/auth/recover")
async def recover_dashboard_password(
    request: Request,
    payload: DashboardLoginRequest,
    response: Response,
    recovery_token: str | None = Header(default=None, alias="X-Dashboard-Recovery-Token"),
) -> dict[str, bool]:
    """Rotate the dashboard password using the separately configured recovery secret."""
    retry_after = await _dashboard_auth_is_limited(request)
    if retry_after:
        _raise_dashboard_auth_rate_limit(retry_after)

    settings = request.app.state.settings
    configured_token = getattr(settings, "paper_dashboard_token", None)
    expected_token = configured_token.get_secret_value() if configured_token is not None else ""
    if (
        len(expected_token) < 32
        or not recovery_token
        or not secrets.compare_digest(recovery_token, expected_token)
    ):
        retry_after = await _record_dashboard_auth_failure(request)
        if retry_after:
            _raise_dashboard_auth_rate_limit(retry_after)
        raise HTTPException(status_code=403, detail="Invalid dashboard recovery token.")

    credential = await _get_dashboard_credential(request)
    if credential is None:
        raise HTTPException(status_code=409, detail="No dashboard password exists; use first-time setup.")

    salt = secrets.token_bytes(24).hex()
    digest = _password_digest(payload.password, salt)
    engine = request.app.state.paper_ledger_repository.engine
    async with engine.begin() as connection:
        result = await connection.execute(text("""
            UPDATE paper_dashboard_credentials
            SET password_salt = :salt,
                password_hash = :digest,
                updated_at_ms = :updated
            WHERE credential_id = 'primary'
        """), {"salt": salt, "digest": digest, "updated": int(time.time() * 1000)})
        if result.rowcount != 1:
            raise HTTPException(status_code=409, detail="Dashboard credentials changed; reload and try again.")

    await _clear_dashboard_auth_failures(request)
    expires_at = int(time.time()) + DASHBOARD_SESSION_SECONDS
    signature = _dashboard_session_signature(digest, expires_at)
    response.set_cookie(
        key=DASHBOARD_SESSION_COOKIE, value=f"{expires_at}.{signature}",
        max_age=DASHBOARD_SESSION_SECONDS, path="/",
        secure=request.url.scheme == "https", httponly=True, samesite="strict",
    )
    return {"authenticated": True, "password_reset": True}


@router.post("/auth/logout")
async def logout_dashboard(request: Request, response: Response) -> dict[str, bool]:
    response.delete_cookie(
        key=DASHBOARD_SESSION_COOKIE, path="/",
        secure=request.url.scheme == "https", httponly=True, samesite="strict",
    )
    return {"authenticated": False}


@router.get("/activity")
async def get_paper_activity(
    request: Request,
    limit: int = Query(default=20, ge=1, le=100),
    before_generated_at_ms: int | None = Query(default=None, ge=1),
    before_audit_id: str | None = Query(default=None, min_length=32, max_length=32),
) -> dict:
    """Return a bounded, cursor-paginated private decision history.

    The first page includes analytics for the dashboard summary. Older pages return
    decision rows only, avoiding repeated all-history aggregate queries.
    """
    await require_dashboard_auth(request)
    if (before_generated_at_ms is None) != (before_audit_id is None):
        raise HTTPException(
            status_code=422,
            detail="Both before_generated_at_ms and before_audit_id are required together.",
        )
    if before_audit_id is not None and any(
        char not in "0123456789abcdef" for char in before_audit_id
    ):
        raise HTTPException(
            status_code=422,
            detail="before_audit_id must be a 32-character lowercase hex ID.",
        )

    repository = request.app.state.paper_ledger_repository
    try:
        page = await repository.list_auto_entry_decision_page(
            limit=limit,
            before_generated_at_ms=before_generated_at_ms,
            before_audit_id=before_audit_id,
        )
        analytics = None
        if before_generated_at_ms is None:
            analytics = await repository.get_auto_entry_decision_analytics(
                now_ms=int(time.time() * 1000),
                timezone_name=request.app.state.settings.default_timezone,
                sample_limit=100,
            )
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper account is not initialized.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "environment": "paper",
        "live_trading_enabled": False,
        "generated_at_ms": int(time.time() * 1000),
        "decisions": page["decisions"],
        "has_more": page["has_more"],
        "next_cursor": page["next_cursor"],
        "analytics": analytics,
    }


@router.get("/activity/{audit_id}")
async def get_paper_activity_detail(request: Request, audit_id: str) -> dict:
    """Return complete private evidence for one decision after dashboard authentication."""
    await require_dashboard_auth(request)
    if (
        len(audit_id) != 32
        or any(char not in "0123456789abcdef" for char in audit_id)
    ):
        raise HTTPException(
            status_code=422,
            detail="audit_id must be a 32-character lowercase hex ID.",
        )
    repository = request.app.state.paper_ledger_repository
    try:
        decision = await repository.get_auto_entry_decision_detail(audit_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if decision is None:
        raise HTTPException(status_code=404, detail="Decision audit not found.")
    return {
        "environment": "paper",
        "live_trading_enabled": False,
        "decision": decision,
    }


@router.get("/shadow-trades")
async def get_paper_shadow_trades(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """Return private hypothetical markouts; this endpoint never interacts with the paper ledger."""
    await require_dashboard_auth(request)
    repository = request.app.state.paper_ledger_repository
    now_ms = int(time.time() * 1000)
    try:
        items = await repository.list_recent_shadow_trades(limit=limit)
        analytics = await repository.get_shadow_trade_analytics(
            now_ms=now_ms,
            sample_limit=500,
        )
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper account is not initialized.") from exc

    horizon_24h = analytics["all_time"]["horizons"]["24h"]
    return {
        "environment": "paper_shadow_only",
        "live_trading_enabled": False,
        "generated_at_ms": now_ms,
        "summary": {
            "total": analytics["all_time"]["total_candidates"],
            "tracking": analytics["all_time"]["tracking_candidates"],
            "resolved_24h": horizon_24h["resolved"],
            "profitable_24h": horizon_24h["profitable"],
            "loss_24h": horizon_24h["loss"],
            "win_rate_24h_pct": horizon_24h["win_rate_pct"],
        },
        "analytics": analytics,
        "items": items,
        "note": (
            "Hypothetical long markouts only. No orders, paper cash, positions or risk settings "
            "are changed. Unavailable future candles remain pending."
        ),
    }


@router.get(
    "/portfolio",
    response_model=PaperPortfolioResponse,
    dependencies=[Depends(require_dashboard_auth)],
)
async def get_paper_portfolio(
    request: Request,
    limit: int = Query(default=25, ge=1, le=100),
) -> PaperPortfolioResponse:
    """Return virtual cash, open positions and recent simulated-fill history."""
    try:
        return await request.app.state.paper_ledger_repository.get_portfolio_snapshot(limit=limit)
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper account is not initialized.") from exc



@router.post(
    "/execute",
    response_model=PaperExecutionOutcome,
    dependencies=[Depends(require_dashboard_auth)],
)
async def execute_paper_entry(
    request: Request,
    payload: PaperEntryRequest,
) -> PaperExecutionOutcome:
    """Run a risk-gated simulated BUY using fresh public market data; never submits an exchange order."""
    try:
        return await request.app.state.paper_execution_service.execute_entry(payload)
    except (BitbankAPIError, BitbankCatalogError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Fresh Bitbank public market data or pair metadata could not be verified; no paper fill was recorded.",
        ) from exc
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper portfolio is not initialized.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc



@router.post(
    "/manage",
    response_model=PaperManageResponse,
    dependencies=[Depends(require_dashboard_auth)],
)
async def manage_paper_positions(request: Request) -> PaperManageResponse:
    """Evaluate stored paper exits and simulate reduce-only SELL fills from public market data."""
    try:
        return await request.app.state.paper_position_manager.manage_positions()
    except (BitbankAPIError, BitbankCatalogError) as exc:
        raise HTTPException(
            status_code=502,
            detail="Fresh public market data or pair metadata is unavailable; no paper exit was recorded.",
        ) from exc
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper position controls or ledger are unavailable.") from exc



@router.get(
    "/scheduler",
    response_model=PaperSchedulerStatus,
    dependencies=[Depends(require_dashboard_auth)],
)
async def get_paper_scheduler_status(request: Request) -> PaperSchedulerStatus:
    """Return local scheduler health and shared database lease ownership."""
    return await request.app.state.paper_position_scheduler.status()



@router.post(
    "/scheduler/run-now",
    dependencies=[Depends(require_dashboard_auth)],
)
async def run_paper_auto_entry_now(request: Request) -> dict:
    """Manually trigger one immediate, risk-gated paper auto-entry cycle."""
    scheduler = request.app.state.paper_position_scheduler
    try:
        outcome = await scheduler.run_auto_entry_now()
    except RuntimeError as exc:
        message = str(exc)
        status_code = 409 if "already running" in message else 429 if "cooldown" in message else 503
        raise HTTPException(status_code=status_code, detail=message) from exc
    return {
        "started": outcome["started"],
        "state": outcome["state"],
        "result": outcome["result"],
        "scheduler": outcome["scheduler"],
        "live_trading_enabled": False,
        "environment": "paper",
    }


@router.get(
    "/performance",
    response_model=PaperPerformanceReport,
    dependencies=[Depends(require_dashboard_auth)],
)
async def get_paper_performance(request: Request) -> PaperPerformanceReport:
    """Return ledger-derived paper performance using fresh ticker marks for open positions."""
    try:
        return await request.app.state.paper_performance_service.get_report(
            now_ms=int(time.time() * 1000)
        )
    except BitbankAPIError as exc:
        raise HTTPException(
            status_code=502,
            detail="Fresh market ticker data is unavailable; performance marks cannot be verified.",
        ) from exc
    except LookupError as exc:
        raise HTTPException(status_code=503, detail="Paper account is not initialized.") from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
