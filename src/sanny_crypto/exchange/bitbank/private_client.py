"""Read-only authenticated Bitbank account client (assets endpoint only)."""
import hashlib
import hmac
import time
import threading
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx


class BitbankPrivateAPIError(RuntimeError):
    """Safe error raised for authenticated Bitbank account queries."""


class BitbankReadOnlyClient:
    """Can only query /v1/user/assets; deliberately has no order/withdraw methods."""

    def __init__(self, api_key: str, api_secret: str, *, base_url: str = "https://api.bitbank.cc/v1", http_client: httpx.AsyncClient | None = None) -> None:
        if not api_key.strip() or not api_secret.strip():
            raise ValueError("Bitbank read-only credentials are not configured.")
        self._api_key = api_key.strip()
        self._api_secret = api_secret.strip()
        self._nonce_lock = threading.Lock()
        self._last_nonce = 0
        self._owns_client = http_client is None
        self._http = http_client or httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=httpx.Timeout(10.0), headers={"User-Agent":"Sanny-Crypto-AI-Trader/0.6.0"})

    async def aclose(self) -> None:
        if self._owns_client:
            await self._http.aclose()

    def _headers(self, path: str) -> dict[str, str]:
        # Bitbank requires a unique increasing nonce. Multiple async callers can
        # otherwise observe the same millisecond timestamp and invalidate one another.
        with self._nonce_lock:
            nonce_value = max(time.time_ns() // 1_000_000, self._last_nonce + 1)
            self._last_nonce = nonce_value
        nonce = str(nonce_value)
        signature = hmac.new(self._api_secret.encode(), f"{nonce}{path}".encode(), hashlib.sha256).hexdigest()
        return {"ACCESS-KEY": self._api_key, "ACCESS-NONCE": nonce, "ACCESS-SIGNATURE": signature}

    async def get_assets(self) -> list[dict[str, Any]]:
        path = "/v1/user/assets"
        try:
            response = await self._http.get("/user/assets", headers=self._headers(path))
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BitbankPrivateAPIError("Bitbank account query failed; verify credentials and read-only API permission.") from exc
        if not isinstance(payload, dict) or payload.get("success") != 1:
            code = None
            if isinstance(payload, dict) and isinstance(payload.get("data"), dict):
                code = payload["data"].get("code")
            raise BitbankPrivateAPIError(f"Bitbank rejected the account query (exchange code: {code}).")
        assets = payload.get("data", {}).get("assets") if isinstance(payload.get("data"), dict) else None
        if not isinstance(assets, list):
            raise BitbankPrivateAPIError("Bitbank account response did not contain an assets list.")
        clean = []
        for item in assets:
            if not isinstance(item, dict):
                continue
            try:
                free = Decimal(str(item.get("free_amount", "0")))
                locked = Decimal(str(item.get("locked_amount", "0")))
                total = Decimal(str(item.get("onhand_amount", "0")))
                if not all(value.is_finite() and value >= 0 for value in (free, locked, total)):
                    raise InvalidOperation
            except (InvalidOperation, ValueError, TypeError):
                raise BitbankPrivateAPIError("Bitbank returned invalid asset amounts.")
            if total == 0 and free == 0 and locked == 0:
                continue
            clean.append({"asset": str(item.get("asset", "")).lower(), "free_amount": str(free), "locked_amount": str(locked), "total_amount": str(total)})
        return sorted(clean, key=lambda item: item["asset"])
