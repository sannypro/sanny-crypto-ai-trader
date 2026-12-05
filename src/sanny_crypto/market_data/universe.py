"""Select the full active quote-currency universe for candle refreshes."""

from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus


def select_active_refresh_pairs(
    pairs: list[BitbankPairInfo],
    statuses: list[BitbankPairStatus],
    *,
    quote_currency: str = "JPY",
) -> list[str]:
    """Return enabled, non-suspended pairs whose exchange status is NORMAL."""
    quote = quote_currency.strip().upper()
    status_by_pair = {item.pair.strip().lower(): item.status for item in statuses}
    selected = {
        item.name.strip().lower()
        for item in pairs
        if item.name.strip()
        and item.quote_asset.strip().upper() == quote
        and item.is_enabled
        and not item.stop_order
        and not item.stop_order_and_cancel
        and not item.stop_buy_order
        and not item.stop_sell_order
        and status_by_pair.get(item.name.strip().lower()) == "NORMAL"
    }
    return sorted(selected)
