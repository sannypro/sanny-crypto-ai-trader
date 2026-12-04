"""Deterministic all-pair JPY candidate filtering and quality ranking."""
from decimal import Decimal
import math
import time

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus
from sanny_crypto.exchange.bitbank.models import Ticker
from sanny_crypto.scanner.models import MarketCandidate, MarketScannerResponse, ScannerFilters

ZERO = Decimal("0")
TEN_THOUSAND = Decimal("10000")


class MarketScannerEngine:
    def __init__(
        self,
        *,
        minimum_turnover_24h_jpy: Decimal = Decimal("5000000"),
        maximum_spread_bps: Decimal = Decimal("30"),
        maximum_ticker_age_seconds: int = 90,
    ) -> None:
        self.minimum_turnover_24h_jpy = minimum_turnover_24h_jpy
        self.maximum_spread_bps = maximum_spread_bps
        self.maximum_ticker_age_seconds = maximum_ticker_age_seconds

    def _scores(
        self, turnover: Decimal, spread_bps: Decimal, age_seconds: Decimal
    ) -> tuple[int, int, int, int]:
        ratio = max(1.0, float(turnover / self.minimum_turnover_24h_jpy))
        liquidity = min(100, int(40 + 20 * math.log10(ratio)))
        spread = max(0, min(100, int(100 - 100 * float(spread_bps / self.maximum_spread_bps))))
        freshness = max(0, min(100, int(100 * (1 - float(age_seconds / self.maximum_ticker_age_seconds)))))
        combined = int(0.50 * liquidity + 0.35 * spread + 0.15 * freshness)
        return liquidity, spread, freshness, max(0, min(100, combined))

    def scan(
        self,
        pairs: list[BitbankPairInfo],
        statuses: list[BitbankPairStatus],
        tickers: list[Ticker],
        *,
        quote_currency: str = "JPY",
        limit: int = 50,
        now_ms: int | None = None,
    ) -> MarketScannerResponse:
        if not 1 <= limit <= 200:
            raise ValueError("Scanner limit must be between 1 and 200.")
        now = now_ms if now_ms is not None else int(time.time() * 1000)
        quote = quote_currency.strip().upper()
        status_by_pair = {item.pair.lower(): item for item in statuses}
        ticker_by_pair = {item.pair.lower(): item for item in tickers}
        candidates: list[MarketCandidate] = []
        universe = [item for item in pairs if item.quote_asset.upper() == quote]

        for pair_info in universe:
            pair = pair_info.name.lower()
            status = status_by_pair.get(pair)
            ticker = ticker_by_pair.get(pair)
            reasons: list[str] = []
            if not pair_info.is_enabled:
                reasons.append("pair_disabled")
            if pair_info.stop_order or pair_info.stop_order_and_cancel:
                reasons.append("orders_suspended")
            if pair_info.stop_buy_order:
                reasons.append("buy_orders_suspended")
            if pair_info.stop_sell_order:
                reasons.append("sell_orders_suspended")
            if status is None:
                reasons.append("exchange_status_unavailable")
                exchange_status = None
                minimum_amount = pair_info.unit_amount
            else:
                exchange_status = status.status
                minimum_amount = max(pair_info.unit_amount, status.min_amount)
                if status.status != "NORMAL":
                    reasons.append(f"exchange_status_{status.status.lower()}")
            if ticker is None:
                reasons.append("ticker_unavailable")
                candidates.append(MarketCandidate(
                    pair=pair, base_asset=pair_info.base_asset.upper(),
                    quote_asset=pair_info.quote_asset.upper(),
                    exchange_status=exchange_status, enabled=pair_info.is_enabled,
                    minimum_order_amount=minimum_amount,
                    maker_fee_rate_quote=pair_info.maker_fee_rate_quote,
                    taker_fee_rate_quote=pair_info.taker_fee_rate_quote,
                    state="rejected", rejection_reasons=reasons,
                ))
                continue

            bid, ask, last, open_price, volume = (
                ticker.buy, ticker.sell, ticker.last, ticker.open, ticker.vol
            )
            timestamp_delta_ms = now - ticker.timestamp
            age_seconds = Decimal(timestamp_delta_ms) / Decimal("1000")
            if timestamp_delta_ms < -300_000:
                reasons.append("ticker_timestamp_in_future")
            elif timestamp_delta_ms > self.maximum_ticker_age_seconds * 1000:
                reasons.append("ticker_stale")
            if min(last, open_price, volume) <= ZERO or ticker.high < ticker.low:
                reasons.append("invalid_market_data")
                mid = turnover = spread_bps = change_pct = None
                liquidity_score = spread_score = freshness_score = candidate_score = 0
            elif bid is None or ask is None:
                # Empty order books can produce null best bid/ask values on Bitbank.
                # Keep the market visible but never mark it tradable without both quotes.
                reasons.append("order_book_quote_unavailable")
                mid = spread_bps = None
                turnover = last * volume
                change_pct = ((last - open_price) / open_price) * Decimal("100")
                liquidity_score = spread_score = freshness_score = candidate_score = 0
            elif min(bid, ask) <= ZERO:
                reasons.append("invalid_market_data")
                mid = turnover = spread_bps = change_pct = None
                liquidity_score = spread_score = freshness_score = candidate_score = 0
            elif ask <= bid:
                reasons.append("locked_or_crossed_market")
                mid = (bid + ask) / Decimal("2")
                turnover = last * volume
                spread_bps = None
                change_pct = ((last - open_price) / open_price) * TEN_THOUSAND / Decimal("100")
                liquidity_score, spread_score, freshness_score, candidate_score = (0, 0, 0, 0)
            else:
                mid = (bid + ask) / Decimal("2")
                spread_bps = ((ask - bid) / mid) * TEN_THOUSAND
                turnover = last * volume
                change_pct = ((last - open_price) / open_price) * Decimal("100")
                liquidity_score, spread_score, freshness_score, candidate_score = self._scores(
                    turnover, spread_bps, max(ZERO, age_seconds)
                )
                if turnover < self.minimum_turnover_24h_jpy:
                    reasons.append("turnover_below_minimum")
                if spread_bps > self.maximum_spread_bps:
                    reasons.append("spread_above_maximum")

            # Pair metadata/status checks and ticker quality checks are all fail-closed.
            eligible = not reasons
            candidates.append(MarketCandidate(
                pair=pair, base_asset=pair_info.base_asset.upper(),
                quote_asset=pair_info.quote_asset.upper(),
                exchange_status=exchange_status, enabled=pair_info.is_enabled,
                minimum_order_amount=minimum_amount,
                maker_fee_rate_quote=pair_info.maker_fee_rate_quote,
                taker_fee_rate_quote=pair_info.taker_fee_rate_quote,
                last_price=last, best_bid=bid, best_ask=ask, spread_bps=spread_bps,
                volume_24h_base=volume, estimated_turnover_24h_jpy=turnover,
                price_change_24h_pct=change_pct, ticker_age_seconds=age_seconds,
                liquidity_score=liquidity_score, spread_score=spread_score,
                freshness_score=freshness_score, candidate_score=candidate_score,
                state="eligible" if eligible else "rejected",
                rejection_reasons=reasons,
            ))

        candidates.sort(key=lambda item: (
            item.state != "eligible", -item.candidate_score,
            -(item.estimated_turnover_24h_jpy or ZERO), item.pair,
        ))
        ranked: list[MarketCandidate] = []
        rank = 0
        for candidate in candidates:
            if candidate.state == "eligible":
                rank += 1
                candidate = candidate.model_copy(update={"rank": rank})
            ranked.append(candidate)

        eligible_count = sum(item.state == "eligible" for item in ranked)
        return MarketScannerResponse(
            generated_at_ms=now, quote_currency=quote,
            universe_count=len(universe), ticker_count=len(tickers),
            eligible_count=eligible_count, rejected_count=len(ranked) - eligible_count,
            filters=ScannerFilters(
                quote_currency=quote,
                minimum_turnover_24h_jpy=self.minimum_turnover_24h_jpy,
                maximum_spread_bps=self.maximum_spread_bps,
                maximum_ticker_age_seconds=self.maximum_ticker_age_seconds,
            ),
            candidates=ranked[:limit],
        )
