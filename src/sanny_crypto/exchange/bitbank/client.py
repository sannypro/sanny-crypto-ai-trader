"""Async client for Bitbank's unauthenticated public REST API."""

import asyncio
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from sanny_crypto.config import Settings, get_settings
from sanny_crypto.exchange.bitbank.models import (
    Candle,
    CandleInterval,
    OrderBook,
    OrderBookLevel,
    Ticker,
    Transaction,
)


_PAIR_PATTERN = re.compile(r"^[a-z0-9]{2,20}_[a-z0-9]{2,20}$")
_SHORT_CANDLE_INTERVALS = {"1min", "5min", "15min", "30min", "1hour"}


class BitbankAPIError(RuntimeError):
    """Raised when Bitbank returns an HTTP or application-level API error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        api_code: int | str | None = None,
        response_excerpt: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.api_code = api_code
        self.response_excerpt = response_excerpt


class InvalidPairError(ValueError):
    """Raised when a pair path segment is not a safe Bitbank pair identifier."""


def normalize_pair(pair: str) -> str:
    normalized = pair.strip().lower()
    if not _PAIR_PATTERN.fullmatch(normalized):
        raise InvalidPairError("Pair must use the Bitbank format, for example btc_jpy.")
    return normalized


def normalize_candle_date(
    interval: CandleInterval,
    requested_date: str | None,
    timezone_name: str = "Asia/Tokyo",
) -> str:
    now = datetime.now(ZoneInfo(timezone_name))
    required_length = 8 if interval in _SHORT_CANDLE_INTERVALS else 4
    if requested_date is None:
        return now.strftime("%Y%m%d" if required_length == 8 else "%Y")
    value = requested_date.strip()
    if not value.isdigit() or len(value) != required_length:
        expected = "YYYYMMDD" if required_length == 8 else "YYYY"
        raise ValueError(f"Date for {interval} candles must use {expected} format.")
    if required_length == 8:
        datetime.strptime(value, "%Y%m%d")
    else:
        datetime.strptime(value, "%Y")
    return value


def _decimal(value: Any, field: str) -> Decimal:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise BitbankAPIError(f"Bitbank returned an invalid {field} value.") from exc
    if not parsed.is_finite():
        raise BitbankAPIError(f"Bitbank returned a non-finite {field} value.")
    return parsed


class BitbankPublicClient:
    """Small async REST adapter. It never signs requests or submits orders."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
        retry_backoff_seconds: float = 0.25,
    ) -> None:
        self.settings = settings or get_settings()
        self._owns_http_client = http_client is None
        self._http = http_client or httpx.AsyncClient(
            base_url=self.settings.bitbank_public_base_url.rstrip("/"),
            timeout=httpx.Timeout(self.settings.bitbank_request_timeout_seconds),
            headers={"User-Agent": "Sanny-Crypto-AI-Trader/0.2.0"},
            follow_redirects=True,
        )
        self._retry_backoff_seconds = max(0.0, retry_backoff_seconds)

    async def __aenter__(self) -> "BitbankPublicClient":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_http_client:
            await self._http.aclose()

    async def _get(self, path: str) -> Any:
        retries = self.settings.bitbank_max_retries
        for attempt in range(retries + 1):
            try:
                response = await self._http.get(path)
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt >= retries:
                    raise BitbankAPIError("Could not reach Bitbank public API.") from exc
                await asyncio.sleep(self._retry_backoff_seconds * (2**attempt))
                continue
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < retries:
                    await asyncio.sleep(self._retry_backoff_seconds * (2**attempt))
                    continue
            if response.status_code >= 400:
                # Public GET responses contain no credentials; retain only a short,
                # single-line excerpt to distinguish edge blocks, rate limits and outages.
                excerpt = " ".join(response.text.split())[:240] or None
                detail = f"Bitbank public API returned HTTP {response.status_code}."
                if excerpt:
                    detail += f" Response: {excerpt}"
                raise BitbankAPIError(
                    detail,
                    status_code=response.status_code,
                    response_excerpt=excerpt,
                )
            try:
                payload = response.json()
            except ValueError as exc:
                raise BitbankAPIError("Bitbank public API returned invalid JSON.") from exc
            if not isinstance(payload, dict) or payload.get("success") != 1:
                code = None
                if isinstance(payload, dict):
                    data = payload.get("data")
                    if isinstance(data, dict):
                        code = data.get("code")
                raise BitbankAPIError(
                    f"Bitbank public API reported an application error (code={code}).",
                    status_code=response.status_code,
                    api_code=code,
                )
            if "data" not in payload:
                raise BitbankAPIError("Bitbank public API response is missing data.")
            return payload["data"]
        raise BitbankAPIError("Bitbank public API retry budget exhausted.")

    async def get_ticker(self, pair: str) -> Ticker:
        pair = normalize_pair(pair)
        data = await self._get(f"/{pair}/ticker")
        try:
            return Ticker.model_validate({"pair": pair, **data})
        except Exception as exc:
            raise BitbankAPIError("Bitbank returned malformed ticker data.") from exc

    async def get_tickers(self, quote_currency: str | None = None) -> list[Ticker]:
        quote = quote_currency.strip().lower() if quote_currency else None
        data = await self._get("/tickers_jpy" if quote == "jpy" else "/tickers")
        if not isinstance(data, list):
            raise BitbankAPIError("Bitbank tickers response is not a list.")
        try:
            tickers = [Ticker.model_validate(item) for item in data]
        except Exception as exc:
            raise BitbankAPIError("Bitbank returned malformed ticker data.") from exc
        if quote is not None:
            tickers = [ticker for ticker in tickers if ticker.pair.endswith(f"_{quote}")]
        return tickers

    async def get_depth(self, pair: str) -> OrderBook:
        pair = normalize_pair(pair)
        data = await self._get(f"/{pair}/depth")
        try:
            asks = [
                OrderBookLevel(price=_decimal(level[0], "ask price"), amount=_decimal(level[1], "ask amount"))
                for level in data.get("asks", [])
            ]
            bids = [
                OrderBookLevel(price=_decimal(level[0], "bid price"), amount=_decimal(level[1], "bid amount"))
                for level in data.get("bids", [])
            ]
            return OrderBook(
                pair=pair, asks=asks, bids=bids, timestamp=data.get("timestamp"),
                sequence_id=str(data["sequenceId"]) if data.get("sequenceId") is not None else None,
                asks_over=_decimal(data.get("asks_over", "0"), "asks_over"),
                bids_under=_decimal(data.get("bids_under", "0"), "bids_under"),
                asks_under=_decimal(data.get("asks_under", "0"), "asks_under"),
                bids_over=_decimal(data.get("bids_over", "0"), "bids_over"),
                ask_market=_decimal(data.get("ask_market", "0"), "ask_market"),
                bid_market=_decimal(data.get("bid_market", "0"), "bid_market"),
            )
        except (IndexError, TypeError, KeyError, ValueError) as exc:
            if isinstance(exc, BitbankAPIError):
                raise
            raise BitbankAPIError("Bitbank returned malformed order-book data.") from exc

    async def get_transactions(self, pair: str, date: str | None = None) -> list[Transaction]:
        pair = normalize_pair(pair)
        if date is not None:
            date = date.strip()
            if not re.fullmatch(r"\d{8}", date):
                raise ValueError("Transaction date must use YYYYMMDD format.")
            datetime.strptime(date, "%Y%m%d")
        suffix = f"/{date}" if date else ""
        data = await self._get(f"/{pair}/transactions{suffix}")
        items = data.get("transactions", []) if isinstance(data, dict) else []
        try:
            return [Transaction.model_validate(item) for item in items]
        except Exception as exc:
            raise BitbankAPIError("Bitbank returned malformed transaction data.") from exc

    async def get_candlesticks(
        self, pair: str, interval: CandleInterval, date: str | None = None,
    ) -> list[Candle]:
        pair = normalize_pair(pair)
        date_part = normalize_candle_date(interval, date, timezone_name=self.settings.default_timezone)
        data = await self._get(f"/{pair}/candlestick/{interval}/{date_part}")
        series = data.get("candlestick", []) if isinstance(data, dict) else []
        selected = next((item for item in series if item.get("type") == interval), None)
        if selected is None:
            raise BitbankAPIError(f"Bitbank response did not contain {interval} candles.")
        candles: list[Candle] = []
        try:
            for row in selected.get("ohlcv", []):
                if len(row) != 6:
                    raise ValueError("OHLCV row must contain six values.")
                candles.append(Candle(
                    pair=pair, interval=interval,
                    open=_decimal(row[0], "candle open"), high=_decimal(row[1], "candle high"),
                    low=_decimal(row[2], "candle low"), close=_decimal(row[3], "candle close"),
                    volume=_decimal(row[4], "candle volume"), timestamp=int(row[5]),
                ))
        except (TypeError, ValueError, IndexError) as exc:
            if isinstance(exc, BitbankAPIError):
                raise
            raise BitbankAPIError("Bitbank returned malformed candlestick data.") from exc
        return candles
