from sanny_crypto.paper.run_summary import (
    append_github_step_summary,
    render_paper_run_summary,
)


def test_render_paper_run_summary_includes_visible_safe_account_and_decision_metrics():
    report = render_paper_run_summary({
        "generated_at_ms": 1_800_000_000_000,
        "scheduler_ran": True,
        "auto_entry_interval_seconds": 3600,
        "auto_entry": {
            "state": "no_trade",
            "analysis_order": "gemini_then_python",
            "generated_at_ms": 1_800_000_000_000,
            "scanner_eligible_pairs": 2,
            "pairs_evaluated": 2,
            "gemini_assessments": [{
                "pair": "btc_jpy",
                "market_bias": "bullish",
                "trend_state": "uptrend",
                "momentum_state": "positive",
                "volatility_risk": "low",
                "liquidity_risk": "moderate",
                "news_risk": "low",
                "abstain": False,
                "model_used": "gemini-3.5-flash-lite",
                "fallback_used": True,
                "thesis": "Trend is positive but all later gates still apply.",
            }],
            "python_validations": [{
                "pair": "btc_jpy",
                "state": "rejected",
                "news_guard_state": "clear",
                "passing_strategies": [],
                "rejection_reasons": ["candidate_not_approved"],
            }],
            "rejection_reasons": ["walk_forward_selection_no_trade"],
        },
        "decision_analytics": {
            "today": {
                "total_decisions": 2,
                "no_trade_count": 2,
                "no_trade_rate_pct": 100,
                "filled_decisions_count": 0,
                "order_linked_decisions_count": 0,
                "fill_linked_decisions_count": 0,
                "scanner_eligible_pair_evaluations": 3,
                "evaluated_pair_total": 2,
                "gemini_model_assessment_counts": {"gemini-3.5-flash-lite": 1},
                "gemini_decisions_with_model_metadata": 1,
                "gemini_primary_model_decisions_count": 0,
                "gemini_fallback_used_decisions_count": 1,
                "gemini_fallback_decision_rate_pct": 100,
                "gemini_model_usage_counts_complete": True,
            },
            "all_time": {
                "total_decisions": 2,
                "no_trade_count": 2,
                "no_trade_rate_pct": 100,
                "filled_decisions_count": 0,
                "order_linked_decisions_count": 0,
                "fill_linked_decisions_count": 0,
                "scanner_eligible_pair_evaluations": 3,
                "evaluated_pair_total": 2,
                "gemini_model_assessment_counts": {
                    "gemini-3.5-flash-lite": 1,
                    "gemini-3.8-flash": 1,
                },
                "gemini_decisions_with_model_metadata": 2,
                "gemini_primary_model_decisions_count": 1,
                "gemini_fallback_used_decisions_count": 1,
                "gemini_fallback_decision_rate_pct": 50,
                "gemini_model_usage_sampled_decisions": 2,
                "gemini_model_usage_counts_complete": True,
                "state_counts": {"no_trade": 2},
                "selected_strategy_counts": {},
                "rejection_reason_counts": [{"reason": "candidate_not_approved", "count": 2}],
                "rejection_reason_counts_complete": True,
            },
        },
        "performance_ledger": {
            "initial_cash_jpy": "100000",
            "cash_balance_jpy": "100000",
            "total_orders": 0,
            "buy_orders": 0,
            "sell_orders": 0,
            "total_fills": 0,
            "total_fees_jpy": "0",
            "net_realized_pnl_jpy": "0",
            "realized_exit_count": 0,
            "winning_exits": 0,
            "losing_exits": 0,
            "win_rate_pct": "0",
            "strategy_realized_outcomes": [],
            "unattributed_exit_count": 0,
        },
        "paper_portfolio": {
            "account": {
                "initial_cash_jpy": "100000",
                "cash_balance_jpy": "100000",
            },
            "open_positions": [],
            "recent_orders": [],
        },
        "position_management": {"actions": []},
        "market_data_refresh": {"pairs_prepared": []},
        "latest_decision_audit": [{
            "generated_at_ms": 1_800_000_000_000,
            "state": "no_trade",
            "gemini_assessments_json": [{
                "pair": "btc_jpy",
                "model_used": "gemini-3.5-flash-lite",
                "fallback_used": True,
            }],
        }],
    })

    assert "# Sanny Crypto AI Trader — Paper Run Report" in report
    assert "PAPER" in report
    assert "¥100,000.00" in report
    assert "NO TRADE" in report
    assert "bullish" in report
    assert "gemini-3.5-flash-lite" in report
    assert "Fallback" in report
    assert "Latest persisted decision audit" in report
    assert "Model used" in report
    assert "candidate_not_approved" in report
    assert "Gemini model usage (bounded audit sample)" in report
    assert "Decisions using fallback" in report
    assert "Model assessments — gemini-3.8-flash" in report
    assert "Realized P&L by entry strategy" in report
    assert "Unattributed legacy exits: 0" in report
    assert "LIVE_TRADING_ENABLED" not in report


def test_append_github_step_summary_writes_markdown(tmp_path):
    destination = tmp_path / "step-summary.md"

    written = append_github_step_summary("# Paper report\n", path=str(destination))

    assert written is True
    assert destination.read_text(encoding="utf-8") == "# Paper report\n\n"


def test_append_github_step_summary_returns_false_without_github_path(monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    assert append_github_step_summary("# Paper report\n") is False
