"""Synthetic dashboard response budgets.

These fixtures are deterministic test contracts, not production measurements.
Response bytes, browser request counts, and database query counts are tracked
separately; passing these tests does not imply a Supabase egress reduction.
"""

import json

import pytest


def _encoded_size(payload: dict) -> int:
    return len(
        json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    )


def _activity_page(limit: int = 20) -> dict:
    """Representative page with bounded per-decision pair and reason projections."""
    all_decisions = []
    for index in range(20):
        pair_summaries = []
        for pair_index in range(8):
            pair = f"pair{pair_index:02d}_jpy"
            pair_summaries.append(
                {
                    "pair": pair,
                    "ai": {
                        "market_bias": "neutral",
                        "trend_state": "mixed",
                        "momentum_state": "moderate",
                        "volatility_risk": "medium",
                        "liquidity_risk": "low",
                        "news_risk": "unknown",
                        "abstain": False,
                        "model_used": "gemini-2.5-flash",
                        "fallback_used": False,
                    },
                    "python": {
                        "state": "rejected",
                        "news_guard_state": "clear",
                        "error_type": None,
                        "passing_strategies": [
                            "trend_pullback",
                            "breakout_20",
                            "balanced_momentum",
                        ],
                        "rejection_reasons": [
                            f"spread_limit:{pair}",
                            f"risk_gate:{pair}",
                        ],
                    },
                }
            )
        rejection_reasons = [
            f"scanner_candidate_rejected:pair{reason_index:02d}_jpy:"
            + "synthetic_detail_" * 5
            for reason_index in range(40)
        ]
        all_decisions.append(
            {
                "audit_id": f"{index:032x}",
                "generated_at_ms": 1_800_000_000_000 - index * 1000,
                "state": "no_trade" if index % 3 else "entry_blocked",
                "scanner_eligible_pairs": 43,
                "pairs_evaluated": 8,
                "selected_pair": "btc_jpy",
                "selected_strategy": "balanced_momentum",
                "selection_status": "reviewed",
                "decision_summary_json": {
                    "version": 1,
                    "pairs": pair_summaries,
                    "rejection_reasons": rejection_reasons,
                    "execution": {
                        "state": "not_attempted",
                        "pair": None,
                        "strategy": None,
                    },
                },
                "gemini_assessments_json": [
                    {"pair": pair["pair"], **pair["ai"]}
                    for pair in pair_summaries
                ],
                "python_validations_json": [
                    {"pair": pair["pair"], **pair["python"]}
                    for pair in pair_summaries
                ],
                "rejection_reasons_json": rejection_reasons,
                "execution_summary_json": None,
            }
        )

    if not 1 <= limit <= len(all_decisions):
        raise ValueError("Synthetic activity limit is outside the fixture range.")
    decisions = all_decisions[:limit]
    return {
        "environment": "paper",
        "live_trading_enabled": False,
        "generated_at_ms": 1_800_000_000_000,
        "decisions": decisions,
        "has_more": len(all_decisions) > limit,
        "next_cursor": (
            {
                "generated_at_ms": decisions[-1]["generated_at_ms"],
                "audit_id": decisions[-1]["audit_id"],
            }
            if len(all_decisions) > limit
            else None
        ),
        "analytics": {
            "generated_at_ms": 1_800_000_000_000,
            "timezone": "Asia/Tokyo",
            "local_date": "2027-01-15",
            "today_start_ms": 1_799_977_200_000,
            "all_time": {
                "total_decisions": 1000,
                "state_counts": {
                    "no_trade": 700,
                    "entry_blocked": 250,
                    "filled": 50,
                },
                "no_trade_count": 700,
                "no_trade_rate_pct": "70",
                "filled_decisions_count": 50,
                "order_linked_decisions_count": 50,
                "fill_linked_decisions_count": 48,
                "unlinked_filled_decisions_count": 0,
                "selected_strategy_counts": {
                    "balanced_momentum": 400,
                    "trend_pullback": 350,
                    "breakout_20": 250,
                },
                "scanner_eligible_pair_evaluations": 43000,
                "evaluated_pair_total": 43000,
                "rejection_reason_counts": [
                    {
                        "reason": f"synthetic_reason_{reason_index:02d}_"
                        + "x" * 200,
                        "count": reason_index + 1,
                    }
                    for reason_index in range(20)
                ],
                "rejection_reason_sample_limit": 100,
                "rejection_reason_sampled_decisions": 100,
                "rejection_reason_counts_complete": False,
                "gemini_model_assessment_counts": {
                    "gemini-2.5-flash": 95,
                    "openrouter/free": 5,
                },
                "gemini_decisions_with_model_metadata": 100,
                "gemini_primary_model_decisions_count": 95,
                "gemini_fallback_used_decisions_count": 5,
                "gemini_fallback_decision_rate_pct": "5",
                "gemini_model_usage_sample_limit": 100,
                "gemini_model_usage_sampled_decisions": 100,
                "gemini_model_usage_counts_complete": False,
            },
            "today": {
                "total_decisions": 100,
                "state_counts": {
                    "no_trade": 70,
                    "entry_blocked": 25,
                    "filled": 5,
                },
                "no_trade_count": 70,
                "no_trade_rate_pct": "70",
                "filled_decisions_count": 5,
                "order_linked_decisions_count": 5,
                "fill_linked_decisions_count": 4,
                "unlinked_filled_decisions_count": 0,
                "selected_strategy_counts": {
                    "balanced_momentum": 40,
                    "trend_pullback": 35,
                    "breakout_20": 25,
                },
                "scanner_eligible_pair_evaluations": 4300,
                "evaluated_pair_total": 4300,
                "rejection_reason_counts": [
                    {
                        "reason": f"synthetic_reason_{reason_index:02d}_"
                        + "x" * 200,
                        "count": reason_index + 1,
                    }
                    for reason_index in range(20)
                ],
                "rejection_reason_sample_limit": 100,
                "rejection_reason_sampled_decisions": 100,
                "rejection_reason_counts_complete": True,
                "gemini_model_assessment_counts": {
                    "gemini-2.5-flash": 95,
                    "openrouter/free": 5,
                },
                "gemini_decisions_with_model_metadata": 100,
                "gemini_primary_model_decisions_count": 95,
                "gemini_fallback_used_decisions_count": 5,
                "gemini_fallback_decision_rate_pct": "5",
                "gemini_model_usage_sample_limit": 100,
                "gemini_model_usage_sampled_decisions": 100,
                "gemini_model_usage_counts_complete": True,
            },
            "realized_ledger_outcomes": {
                "attribution_scope": "account_level_only",
                "individual_decision_attribution_available": False,
                "realized_pnl_jpy": "12000",
                "realized_exit_count": 160,
                "winning_exits": 100,
                "losing_exits": 50,
                "breakeven_exits": 10,
                "gross_profit_jpy": "90000",
                "gross_loss_jpy": "-78000",
                "profit_factor": "1.15",
                "note": (
                    "Realized exits are account-level only. The current realized-exit "
                    "ledger does not retain the originating decision/order ID, so "
                    "these values are not attributed to individual decisions or strategies."
                ),
            },
        },
    }

def _decision_detail() -> dict:
    return {
        "environment": "paper",
        "live_trading_enabled": False,
        "decision": {
            "audit_id": "a" * 32,
            "generated_at_ms": 1_800_000_000_000,
            "state": "entry_blocked",
            "selected_pair": "btc_jpy",
            "gemini_assessments_json": [
                {
                    "pair": "btc_jpy",
                    "model_used": "gemini",
                    "thesis": "Synthetic regression fixture; no live recommendation.",
                    "confidence": 0.61,
                    "reasons": ["trend_alignment", "spread_limit"],
                }
            ],
            "python_validations_json": [
                {
                    "pair": "btc_jpy",
                    "approved": False,
                    "reasons": ["risk_gate"],
                    "metrics": {"spread_bps": 12.0, "volatility_pct": 1.8},
                }
            ],
            "execution_json": {
                "attempted": False,
                "orders_created": 0,
                "fills_created": 0,
            },
            "risk_json": {
                "approved": False,
                "checks": ["daily_loss", "exposure", "position_limit"],
            },
        },
    }


def _scheduler_status() -> dict:
    return {
        "enabled": True,
        "running": False,
        "interval_seconds": 15,
        "lease_seconds": 90,
        "auto_entry_enabled": True,
        "auto_entry_interval_seconds": 3600,
        "last_auto_entry_started_at_ms": 1_800_000_000_000,
        "last_auto_entry_completed_at_ms": 1_800_000_002_000,
        "last_auto_entry_success_at_ms": 1_800_000_002_000,
        "last_auto_entry_state": "no_trade",
        "last_auto_entry_error": None,
        "last_auto_entry_model": "gemini",
        "last_started_at_ms": 1_800_000_000_000,
        "last_completed_at_ms": 1_800_000_002_000,
        "last_success_at_ms": 1_800_000_002_000,
        "runs_completed": 100,
        "runs_skipped_lease": 2,
        "last_error": None,
        "last_result": None,
        "shared_lease_owner": None,
        "shared_lease_until_ms": None,
    }


def _portfolio() -> dict:
    return {
        "account": {
            "account_id": "default",
            "environment": "paper",
            "quote_currency": "JPY",
            "initial_cash_jpy": "500000",
            "cash_balance_jpy": "420000",
            "created_at_ms": 1_799_000_000_000,
            "updated_at_ms": 1_800_000_000_000,
        },
        "open_positions": [
            {
                "pair": f"{pair}_jpy",
                "quantity": "0.001",
                "average_entry_price": "10000000",
                "cost_basis_jpy": "10000",
                "realized_pnl_jpy": "0",
                "opened_at_ms": 1_799_900_000_000,
                "updated_at_ms": 1_800_000_000_000,
                "stop_price_jpy": "9800000",
                "target_price_jpy": "10300000",
                "trailing_stop_bps": "0",
                "high_watermark_price_jpy": "10100000",
                "target_triggered": False,
                "controls_active": True,
                "unit_amount": "10000",
                "minimum_amount": "500",
            }
            for pair in ("btc", "eth", "sol")
        ],
        "recent_orders": [
            {
                "order_id": f"order-{index}",
                "account_id": "default",
                "idempotency_key": f"key-{index}",
                "pair": "btc_jpy",
                "side": "buy" if index % 2 == 0 else "sell",
                "order_type": "market",
                "requested_quantity": "0.001",
                "filled_quantity": "0.001",
                "average_fill_price": "10000000",
                "fee_paid_jpy": "10",
                "status": "filled",
                "created_at_ms": 1_800_000_000_000 - index * 1000,
                "updated_at_ms": 1_800_000_000_000 - index * 1000,
                "metadata": {"source": "paper", "reason": "synthetic"},
            }
            for index in range(25)
        ],
        "recent_fills": [
            {
                "fill_id": f"fill-{index}",
                "order_id": f"order-{index}",
                "account_id": "default",
                "pair": "btc_jpy",
                "side": "buy",
                "quantity": "0.001",
                "price": "10000000",
                "notional_jpy": "10000",
                "fee_jpy": "10",
                "timestamp_ms": 1_800_000_000_000 - index * 1000,
            }
            for index in range(25)
        ],
        "recent_ledger_entries": [
            {
                "entry_id": f"entry-{index}",
                "account_id": "default",
                "order_id": f"order-{index}",
                "fill_id": f"fill-{index}",
                "entry_type": "buy_fill",
                "amount_jpy": "-10010",
                "balance_after_jpy": str(420000 + index * 10010),
                "timestamp_ms": 1_800_000_000_000 - index * 1000,
                "metadata": {"source": "paper"},
            }
            for index in range(25)
        ],
        "note": "Synthetic paper portfolio fixture.",
    }


def _shadow_trades() -> dict:
    items = [
        {
            "shadow_id": f"shadow-{index}",
            "audit_id": f"{index:032x}",
            "generated_at_ms": 1_800_000_000_000 - index * 1000,
            "pair": "btc_jpy",
            "strategy": "trend_pullback",
            "blocked_stage": "python",
            "rejection_reasons_json": [
                "spread_limit:btc_jpy",
                "risk_gate:btc_jpy",
                "trend_confirmation_missing:btc_jpy",
            ],
            "entry_price_jpy": "10000000",
            "horizon_results_json": {
                "1h": {
                    "state": "pending",
                    "evaluated_at_ms": None,
                    "mark_price_jpy": None,
                    "return_pct": None,
                },
                "4h": {
                    "state": "pending",
                    "evaluated_at_ms": None,
                    "mark_price_jpy": None,
                    "return_pct": None,
                },
                "24h": {
                    "state": "pending",
                    "evaluated_at_ms": None,
                    "mark_price_jpy": None,
                    "return_pct": None,
                },
            },
        }
        for index in range(100)
    ]
    return {
        "environment": "paper_shadow_only",
        "live_trading_enabled": False,
        "generated_at_ms": 1_800_000_000_000,
        "summary": {
            "total": 100,
            "tracking": 80,
            "resolved_24h": 20,
            "profitable_24h": 12,
            "loss_24h": 8,
            "win_rate_24h_pct": "60",
        },
        "analytics": {
            "all_time": {
                "total_candidates": 100,
                "tracking_candidates": 80,
                "horizons": {
                    "24h": {
                        "resolved": 20,
                        "profitable": 12,
                        "loss": 8,
                        "win_rate_pct": "60",
                    }
                },
            }
        },
        "items": items,
        "note": "Synthetic hypothetical markout fixture; no orders or ledger writes.",
    }

def _performance() -> dict:
    return {
        "generated_at_ms": 1_800_000_000_000,
        "currency": "JPY",
        "environment": "paper",
        "initial_cash_jpy": "500000",
        "cash_balance_jpy": "420000",
        "marked_position_value_jpy": "85000",
        "unrealized_pnl_jpy": "5000",
        "realized_pnl_jpy": "1200",
        "total_pnl_jpy": "6200",
        "equity_jpy": "505000",
        "total_return_pct": "1.24",
        "daily_pnl_jpy": "900",
        "daily_return_pct": "0.18",
        "total_orders": 40,
        "buy_orders": 24,
        "sell_orders": 16,
        "total_fills": 40,
        "realized_exit_count": 16,
        "winning_exits": 10,
        "losing_exits": 5,
        "breakeven_exits": 1,
        "win_rate_pct": "62.5",
        "gross_profit_jpy": "9000",
        "gross_loss_jpy": "-7800",
        "profit_factor": "1.15",
        "average_winning_exit_jpy": "900",
        "average_losing_exit_jpy": "-1560",
        "total_fees_jpy": "800",
        "buy_turnover_jpy": "250000",
        "sell_turnover_jpy": "170000",
        "open_positions": 3,
        "active_positions": ["btc_jpy", "eth_jpy", "sol_jpy"],
        "strategy_attribution": [
            {
                "strategy": strategy,
                "realized_exit_count": 5,
                "winning_exits": 3,
                "losing_exits": 2,
                "breakeven_exits": 0,
                "win_rate_pct": "60",
                "net_realized_pnl_jpy": "1200",
                "gross_profit_jpy": "3000",
                "gross_loss_jpy": "-1800",
                "profit_factor": "1.67",
                "open_positions": [],
            }
            for strategy in ("trend_pullback", "breakout_20", "balanced_momentum")
        ],
        "unattributed_realized_exit_count": 1,
        "unattributed_realized_pnl_jpy": "100",
        "unattributed_open_positions": [],
        "note": "Synthetic paper performance fixture; not a forecast.",
    }


PAYLOAD_BUDGETS = {
    "activity_page_limit_1": (lambda: _activity_page(1), 50_000),
    "activity_page_limit_20": (_activity_page, 450_000),
    "decision_detail": (_decision_detail, 12_000),
    "scheduler_status": (_scheduler_status, 4_000),
    "portfolio": (_portfolio, 32_000),
    "shadow_trades": (_shadow_trades, 90_000),
    "performance": (_performance, 8_000),
}


@pytest.mark.parametrize(
    ("resource", "fixture", "maximum_bytes"),
    [
        (name, factory, budget)
        for name, (factory, budget) in PAYLOAD_BUDGETS.items()
    ],
)
def test_synthetic_dashboard_payload_stays_within_resource_budget(
    resource, fixture, maximum_bytes
):
    payload = fixture()
    actual_bytes = _encoded_size(payload)

    assert actual_bytes <= maximum_bytes, (
        f"synthetic {resource} payload is {actual_bytes} bytes; "
        f"budget is {maximum_bytes} bytes"
    )
