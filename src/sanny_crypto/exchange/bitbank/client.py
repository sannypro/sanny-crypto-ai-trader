"""Async client for Bitbank's unauthenticated public REST API."""

import asyncio
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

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
    *,
    now_utc: datetime | None = None,
) -> str:
    """Return Bitbank's UTC-keyed candle date.

    Bitbank groups intraday candle history by UTC calendar day. Keep
    timezone_name in the signature for backwards compatibility with callers
    that previously supplied the app's local timezone.
    """
    del timezone_name
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware.")
    now = now.astimezone(timezone.utc)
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
        # Keep public REST traffic below Bitbank's documented query ceiling,
        # even when candle refresh fans out across several pairs.
        self._request_semaphore = asyncio.Semaphore(4)
        # Keep at least two shared request slots available for freshness-critical
        # 1m candles. Slow refresh and historical backfill share the low-priority cap.
        self._low_priority_request_semaphore = asyncio.Semaphore(2)
        self._request_start_lock = asyncio.Lock()
        self._last_request_started_at = 0.0
        self._minimum_request_interval_seconds = 0.30

    async def __aenter__(self) -> "BitbankPublicClient":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_http_client:
            await self._http.aclose()

    async def _perform_limited_get(self, path: str) -> httpx.Response:
        """Apply the shared in-flight bound and request-start pacing."""
        async with self._request_semaphore:
            async with self._request_start_lock:
                loop = asyncio.get_running_loop()
                elapsed = loop.time() - self._last_request_started_at
                wait_seconds = self._minimum_request_interval_seconds - elapsed
                if wait_seconds > 0:
                    await asyncio.sleep(wait_seconds)
                self._last_request_started_at = loop.time()
            return await self._http.get(path)

    async def _rate_limited_get(
        self, path: str, *, priority: bool = False
    ) -> httpx.Response:
        """Reserve request capacity for freshness-critical candle refreshes."""
        if priority:
            return await self._perform_limited_get(path)
        async with self._low_priority_request_semaphore:
            return await self._perform_limited_get(path)

    async def _get(self, path: str, *, priority: bool = False) -> Any:
        retries = self.settings.bitbank_max_retries
        for attempt in range(retries + 1):
            try:
                response = await self._rate_limited_get(path, priority=priority)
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
                # single-line excerpt and the exchange's safe numeric error code.
                excerpt = " ".join(response.text.split())[:240] or None
                api_code = None
                try:
                    error_payload = response.json()
                    error_data = (
                        error_payload.get("data")
                        if isinstance(error_payload, dict) else None
                    )
                    if isinstance(error_data, dict):
                        api_code = error_data.get("code")
                except ValueError:
                    pass
                detail = f"Bitbank public API returned HTTP {response.status_code}."
                if api_code is not None:
                    detail += f" API code: {api_code}."
                if excerpt:
                    detail += f" Response: {excerpt}"
                raise BitbankAPIError(
                    detail,
                    status_code=response.status_code,
                    api_code=api_code,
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
        self,
        pair: str,
        interval: CandleInterval,
        date: str | None = None,
        *,
        lookback_seconds: int = 14_400,
        now_utc: datetime | None = None,
        priority: bool = False,
    ) -> list[Candle]:
        pair = normalize_pair(pair)
        if lookback_seconds < 0:
            raise ValueError("Candle lookback cannot be negative.")
        now = now_utc or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError("now_utc must be timezone-aware.")
        now = now.astimezone(timezone.utc)
        today_utc = now.date()
        date_part = normalize_candle_date(
            interval, date, timezone_name=self.settings.default_timezone, now_utc=now
        )
        request_dates = [date_part]
        current_date_text = today_utc.strftime("%Y%m%d")
        # Fetch yesterday only when the requested rolling lookback actually
        # crosses UTC midnight. Outside that window, one REST call is enough.
        seconds_since_midnight = (
            now.hour * 3_600 + now.minute * 60 + now.second
        )
        if (
            date is None
            and interval in _SHORT_CANDLE_INTERVALS
            and lookback_seconds > seconds_since_midnight
        ):
            previous_utc_day = (today_utc - timedelta(days=1)).strftime("%Y%m%d")
            request_dates = [previous_utc_day, current_date_text]

        candles: list[Candle] = []
        for date_index, request_date in enumerate(request_dates):
            if date_index:
                # Keep the two-day rolling query below the public REST request rate.
                await asyncio.sleep(0.15)
            try:
                data = await self._get(
                    f"/{pair}/candlestick/{interval}/{request_date}",
                    priority=priority,
                )
            except BitbankAPIError as exc:
                # Bitbank may return 404/code 10000 briefly at the start of a
                # new UTC day before its first candle is published. Yesterday's
                # closed bars are still useful; downstream freshness checks decide
                # whether they are recent enough for any paper-trade decision.
                if (
                    date is None
                    and request_date == current_date_text
                    and exc.status_code == 404
                    and str(exc.api_code) == "10000"
                ):
                    continue
                raise

            series = data.get("candlestick", []) if isinstance(data, dict) else []
            selected = next(
                (item for item in series if item.get("type") == interval), None
            )
            if selected is None:
                if request_date == current_date_text and date is None:
                    continue
                raise BitbankAPIError(
                    f"Bitbank response did not contain {interval} candles."
                )
            try:
                for row in selected.get("ohlcv", []):
                    if len(row) != 6:
                        raise ValueError("OHLCV row must contain six values.")
                    candles.append(Candle(
                        pair=pair,
                        interval=interval,
                        open=_decimal(row[0], "candle open"),
                        high=_decimal(row[1], "candle high"),
                        low=_decimal(row[2], "candle low"),
                        close=_decimal(row[3], "candle close"),
                        volume=_decimal(row[4], "candle volume"),
                        timestamp=int(row[5]),
                    ))
            except (TypeError, ValueError, IndexError) as exc:
                if isinstance(exc, BitbankAPIError):
                    raise
                raise BitbankAPIError(
                    "Bitbank returned malformed candlestick data."
                ) from exc

        return sorted(candles, key=lambda candle: candle.timestamp)
