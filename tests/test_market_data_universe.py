from sanny_crypto.exchange.bitbank.catalog import BitbankPairInfo, BitbankPairStatus
from sanny_crypto.market_data.universe import select_active_refresh_pairs


def pair(name, quote="JPY", **kwargs):
    return BitbankPairInfo(
        name=name,
        base_asset=name.split("_")[0],
        quote_asset=quote,
        **kwargs,
    )


def test_selects_all_enabled_normal_jpy_pairs():
    pairs = [pair("btc_jpy"), pair("eth_jpy"), pair("btc_usdt", quote="USDT")]
    statuses = [
        BitbankPairStatus(pair="btc_jpy", status="NORMAL"),
        BitbankPairStatus(pair="eth_jpy", status="NORMAL"),
        BitbankPairStatus(pair="btc_usdt", status="NORMAL"),
    ]
    assert select_active_refresh_pairs(pairs, statuses) == ["btc_jpy", "eth_jpy"]


def test_excludes_disabled_suspended_or_non_normal_pairs():
    pairs = [
        pair("btc_jpy"),
        pair("eth_jpy", stop_buy_order=True),
        pair("xrp_jpy", is_enabled=False),
        pair("ltc_jpy"),
    ]
    statuses = [
        BitbankPairStatus(pair="btc_jpy", status="NORMAL"),
        BitbankPairStatus(pair="eth_jpy", status="NORMAL"),
        BitbankPairStatus(pair="xrp_jpy", status="NORMAL"),
        BitbankPairStatus(pair="ltc_jpy", status="HALT"),
    ]
    assert select_active_refresh_pairs(pairs, statuses) == ["btc_jpy"]


def test_pair_without_exchange_status_is_not_refreshable():
    assert select_active_refresh_pairs([pair("btc_jpy")], []) == []
