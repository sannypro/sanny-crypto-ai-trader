from decimal import Decimal

from sanny_crypto.analysis.models import AnalysisCandle
from sanny_crypto.strategy.engine import StrategyResearchEngine
from sanny_crypto.strategy.models import NewsGuardSummary


def frame(pair, interval, count=180, start=1_800_000_000_000, duration=60_000):
    result = []
    price = Decimal("100")
    for index in range(count):
        price += Decimal("0.08") + Decimal(str((index % 5) - 2)) / Decimal("100")
        result.append(AnalysisCandle(
            pair=pair, interval=interval, open=price - Decimal("0.05"),
            high=price + Decimal("0.1"), low=price - Decimal("0.1"),
            close=price, volume=Decimal("1000") + Decimal(index % 7) * 50,
            timestamp=start + index * duration, is_closed=True,
        ))
    return result


def clear_news():
    return NewsGuardSummary(
        state="clear", checked_articles=10, high_impact_articles=0,
        flags=["recent_news_ingested_no_high_impact_rule_match"],
    )


def test_strategy_engine_returns_long_only_candidates_with_fee_hurdle():
    now = 1_800_000_000_000 + 180 * 60_000
    frames = {
        "1min": frame("btc_jpy", "1min", start=now - 180 * 60_000, duration=60_000),
        "5min": frame("btc_jpy", "5min", start=now - 180 * 5 * 60_000, duration=300_000),
        "15min": frame("btc_jpy", "15min", start=now - 180 * 15 * 60_000, duration=900_000),
    }
    result = StrategyResearchEngine().evaluate(
        "btc_jpy", frames, news_guard=clear_news(), now_ms=now,
    )
    assert {candidate.strategy for candidate in result.candidates} == {
        "trend_pullback", "confirmed_breakout", "mean_reversion", "dip_buying",
    }
    assert all(candidate.side == "long_spot_only" for candidate in result.candidates)
    assert all(candidate.estimated_round_trip_cost_bps == Decimal("44") for candidate in result.candidates)
    assert result.trade_execution_enabled is False
    assert all(candidate.entry_reference_price is not None for candidate in result.candidates)


def test_strategy_engine_marks_news_unknown_and_blocks_research_candidate():
    now = 1_800_000_000_000 + 180 * 60_000
    frames = {
        "1min": frame("btc_jpy", "1min", start=now - 180 * 60_000, duration=60_000),
        "5min": frame("btc_jpy", "5min", start=now - 180 * 5 * 60_000, duration=300_000),
        "15min": frame("btc_jpy", "15min", start=now - 180 * 15 * 60_000, duration=900_000),
    }
    news = NewsGuardSummary(state="unavailable", checked_articles=0, high_impact_articles=0)
    result = StrategyResearchEngine().evaluate("btc_jpy", frames, news_guard=news, now_ms=now)
    assert all("news_guard_not_clear" in candidate.rejection_reasons for candidate in result.candidates)


def test_strategy_engine_rejects_insufficient_multi_timeframe_history():
    result = StrategyResearchEngine().evaluate(
        "btc_jpy", {"1min": frame("btc_jpy", "1min", count=20)},
        news_guard=clear_news(), now_ms=1_800_000_000_000,
    )
    assert all(candidate.state == "insufficient_data" for candidate in result.candidates)
    assert "insufficient_5min_closed_candles" in result.candidates[0].rejection_reasons


def test_pair_specific_taker_fee_changes_round_trip_cost_hurdle():
    now = 1_800_000_000_000 + 180 * 60_000
    frames = {
        "1min": frame("btc_jpy", "1min", start=now - 180 * 60_000, duration=60_000),
        "5min": frame("btc_jpy", "5min", start=now - 180 * 5 * 60_000, duration=300_000),
        "15min": frame("btc_jpy", "15min", start=now - 180 * 15 * 60_000, duration=900_000),
    }
    result = StrategyResearchEngine().evaluate(
        "btc_jpy",
        frames,
        news_guard=clear_news(),
        fee_bps_per_side=Decimal("10"),
        fee_source="bitbank_pair_metadata",
        now_ms=now,
    )

    assert result.fee_source == "bitbank_pair_metadata"
    assert all(
        candidate.assumed_taker_fee_bps_per_side == Decimal("10")
        for candidate in result.candidates
    )
    # 10 bps fee per side + 5 bps slippage per side + 10 bps spread buffer.
    assert all(
        candidate.estimated_round_trip_cost_bps == Decimal("40")
        for candidate in result.candidates
    )
