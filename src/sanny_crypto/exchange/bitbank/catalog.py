"""Unauthenticated Bitbank spot-pair metadata and exchange-status client."""
from decimal import Decimal
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict


class BitbankCatalogError(RuntimeError):
    """Raised when public pair metadata or exchange status cannot be read."""


class BitbankPairInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    base_asset: str
    quote_asset: str
    maker_fee_rate_quote: Decimal | None = None
    taker_fee_rate_quote: Decimal | None = None
    unit_amount: Decimal = Decimal("0")
    market_max_amount: Decimal | None = None
    is_enabled: bool = True
    stop_order: bool = False
    stop_order_and_cancel: bool = False
    stop_buy_order: bool = False
    stop_sell_order: bool = False


class BitbankPairStatus(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pair: str
    status: Literal["NORMAL", "BUSY", "VERY_BUSY", "HALT"] | str
    min_amount: Decimal = Decimal("0")


class BitbankMarketCatalogClient:
    """Reads only public market metadata; never signs requests or sends orders."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.bitbank.cc/v1",
        timeout_seconds: float = 8.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._owns_http_client = http_client is None
        normalized_base_url = base_url.rstrip("/") + "/"
        self._http = http_client or httpx.AsyncClient(
            base_url=normalized_base_url,
            timeout=httpx.Timeout(timeout_seconds),
            headers={"User-Agent": "Sanny-Crypto-AI-Trader/0.6.0"},
            follow_redirects=True,
        )

    async def _get_data(self, path: str) -> dict[str, Any]:
        try:
            response = await self._http.get(path.lstrip("/"))
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BitbankCatalogError("Could not read Bitbank public market catalogue.") from exc
        if not isinstance(payload, dict) or payload.get("success") != 1:
            raise BitbankCatalogError("Bitbank public market catalogue returned an API error.")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise BitbankCatalogError("Bitbank public market catalogue returned malformed data.")
        return data

    async def get_pairs(self) -> list[BitbankPairInfo]:
        data = await self._get_data("/spot/pairs")
        rows = data.get("pairs")
        if not isinstance(rows, list):
            raise BitbankCatalogError("Bitbank pair catalogue is missing its pairs list.")
        try:
            return [BitbankPairInfo.model_validate(item) for item in rows]
        except Exception as exc:
            raise BitbankCatalogError("Bitbank returned malformed pair metadata.") from exc

    async def get_statuses(self) -> list[BitbankPairStatus]:
        data = await self._get_data("/spot/status")
        rows = data.get("statuses")
        if not isinstance(rows, list):
            raise BitbankCatalogError("Bitbank status catalogue is missing its statuses list.")
        try:
            return [BitbankPairStatus.model_validate(item) for item in rows]
        except Exception as exc:
            raise BitbankCatalogError("Bitbank returned malformed pair status.") from exc

    async def aclose(self) -> None:
        if self._owns_http_client:
            await self._http.aclose()
