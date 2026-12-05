"""Human-readable GitHub Actions summary for each paper-trading cycle."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo


def _text(value, *, limit: int = 180) -> str:
    if value is None:
        result = "—"
    elif isinstance(value, (list, tuple)):
        result = ", ".join(str(item) for item in value) if value else "—"
    else:
        result = str(value)
    result = " ".join(result.replace("|", "\\|").replace("\n", " ").split())
    return result[:limit] + ("…" if len(result) > limit else "")


def _decimal(value) -> Decimal | None:
    if value is None:
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def _jpy(value) -> str:
    number = _decimal(value)
    return "—" if number is None else f"¥{number:,.2f}"


def _pct(value) -> str:
    number = _decimal(value)
    return "—" if number is None else f"{number:,.2f}%"


def _timestamp(value, timezone_name: str) -> str:
    if not value:
        return "—"
    try:
        return datetime.fromtimestamp(
            int(value) / 1000, ZoneInfo(timezone_name)
        ).strftime("%Y-%m-%d %H:%M:%S %Z")
    except (TypeError, ValueError, OverflowError):
        return "—"


def _table(headers: list[str], rows: list[list[object]]) -> str:
    header = "| " + " | ".join(headers) + " |"
    rule = "| " + " | ".join("---" for _ in headers) + " |"
    body = [
        "| " + " | ".join(_text(cell, limit=260) for cell in row) + " |"
        for row in rows
    ]
    if not body:
        body = ["| " + " | ".join("—" for _ in headers) + " |"]
    return "\n".join([header, rule, *body])


def render_paper_run_summary(snapshot: dict, *, timezone_name: str = "Asia/Tokyo") -> str:
    """Render only bounded, user-facing paper metrics; never include secrets or raw prompts."""
    generated_at_ms = snapshot.get("generated_at_ms")
    analytics = snapshot.get("decision_analytics") or {}
    all_time = analytics.get("all_time") or {}
    today = analytics.get("today") or {}
    ledger = snapshot.get("performance_ledger") or {}
    performance = snapshot.get("performance_report") or {}
    portfolio = snapshot.get("paper_portfolio") or {}
    account = portfolio.get("account") or {}
    auto_entry = snapshot.get("auto_entry") or {}
    latest_audits = snapshot.get("latest_decision_audit") or []
    latest_audit = latest_audits[0] if latest_audits else {}
    latest_gemini_items = latest_audit.get("gemini_assessments_json") or []
    latest_gemini = latest_gemini_items[0] if latest_gemini_items else {}
    market = snapshot.get("market_data_refresh") or {}
    position_management = snapshot.get("position_management") or {}

    lines = [
        "# Sanny Crypto AI Trader — Paper Run Report",
        "",
        f"**সময়:** {_timestamp(generated_at_ms, timezone_name)}  ",
        "**Mode:** PAPER  ",
        "**Live trading:** DISABLED  ",
        f"**Scheduler cycle:** {'completed' if snapshot.get('scheduler_ran') else 'skipped / not completed'}",
        "",
        "> এই রিপোর্ট virtual paper account-এর। এখানে কোনো real exchange order পাঠানো হয় না।",
        "",
        "## Account snapshot",
        "",
        _table(
            ["Metric", "Value"],
            [
                ["Initial virtual cash", _jpy(account.get("initial_cash_jpy", ledger.get("initial_cash_jpy")))],
                ["Current virtual cash", _jpy(account.get("cash_balance_jpy", ledger.get("cash_balance_jpy")))],
                ["Equity (fresh market marks)", _jpy(performance.get("equity_jpy")) if performance else "Not available in this run"],
                ["Total P&L", _jpy(performance.get("total_pnl_jpy")) if performance else "Not available in this run"],
                ["Total return", _pct(performance.get("total_return_pct")) if performance else "Not available in this run"],
                ["Realized P&L", _jpy(ledger.get("net_realized_pnl_jpy"))],
                ["Fees paid", _jpy(ledger.get("total_fees_jpy"))],
                ["Orders / fills", f"{ledger.get('total_orders', 0)} / {ledger.get('total_fills', 0)}"],
                ["BUY / SELL orders", f"{ledger.get('buy_orders', 0)} / {ledger.get('sell_orders', 0)}"],
                ["Open positions", str(len(portfolio.get("open_positions") or []))],
                ["Win rate (realized exits)", _pct(ledger.get("win_rate_pct"))],
                ["Profit factor", _text(ledger.get("profit_factor") if ledger.get("profit_factor") is not None else "Not defined yet")],
            ],
        ),
        "",
        "## Latest auto-entry analysis",
        "",
        _table(
            ["Metric", "Result"],
            [
                ["Latest entry state", _text(auto_entry.get("state", "No entry result recorded yet"))],
                ["Analysis order", _text(auto_entry.get("analysis_order"))],
                ["Scanner-eligible pairs", str(auto_entry.get("scanner_eligible_pairs", 0))],
                ["Pairs evaluated", str(auto_entry.get("pairs_evaluated", 0))],
                ["Selected pair", _text(auto_entry.get("selected_pair"))],
                ["Selected strategy", _text(auto_entry.get("selected_strategy"))],
                ["Decision time", _timestamp(auto_entry.get("generated_at_ms"), timezone_name)],
                ["Configured entry interval", f"{snapshot.get('auto_entry_interval_seconds', 3600)} seconds"],
            ],
        ),
        "",
        "## Decision analytics",
        "",
        _table(
            ["Metric", "Today (JST)", "All time"],
            [
                ["Total decisions", str(today.get("total_decisions", 0)), str(all_time.get("total_decisions", 0))],
                ["NO TRADE", str(today.get("no_trade_count", 0)), str(all_time.get("no_trade_count", 0))],
                ["NO TRADE rate", _pct(today.get("no_trade_rate_pct")), _pct(all_time.get("no_trade_rate_pct"))],
                ["Filled decisions", str(today.get("filled_decisions_count", 0)), str(all_time.get("filled_decisions_count", 0))],
                ["Order-linked decisions", str(today.get("order_linked_decisions_count", 0)), str(all_time.get("order_linked_decisions_count", 0))],
                ["Fill-linked decisions", str(today.get("fill_linked_decisions_count", 0)), str(all_time.get("fill_linked_decisions_count", 0))],
                ["Eligible-pair evaluations", str(today.get("scanner_eligible_pair_evaluations", 0)), str(all_time.get("scanner_eligible_pair_evaluations", 0))],
                ["Pairs evaluated", str(today.get("evaluated_pair_total", 0)), str(all_time.get("evaluated_pair_total", 0))],
            ],
        ),
        "",
    ]

    state_counts = all_time.get("state_counts") or {}
    strategy_counts = all_time.get("selected_strategy_counts") or {}
    lines.extend([
        "**All-time decision states:** " + (
            ", ".join(f"{_text(key)}: {value}" for key, value in sorted(state_counts.items()))
            if state_counts else "No decisions recorded yet"
        ),
        "",
        "**Selected strategies:** " + (
            ", ".join(f"{_text(key)}: {value}" for key, value in sorted(strategy_counts.items()))
            if strategy_counts else "No strategy selections recorded yet"
        ),
        "",
        "### Most common rejection reasons (bounded sample)",
        "",
    ])
    reasons = all_time.get("rejection_reason_counts") or []
    lines.append(_table(
        ["Reason", "Count"],
        [[item.get("reason"), item.get("count")] for item in reasons[:10]],
    ))
    if not all_time.get("rejection_reason_counts_complete", True):
        lines.extend([
            "",
            f"Note: rejection reasons cover only {all_time.get('rejection_reason_sampled_decisions', 0)} "
            f"of {all_time.get('total_decisions', 0)} all-time decisions (bounded sample).",
        ])

    today_models = today.get("gemini_model_assessment_counts") or {}
    all_time_models = all_time.get("gemini_model_assessment_counts") or {}
    model_names = sorted(set(today_models) | set(all_time_models))
    model_usage_rows = [
        [
            "Decisions with model metadata",
            today.get("gemini_decisions_with_model_metadata", 0),
            all_time.get("gemini_decisions_with_model_metadata", 0),
        ],
        [
            "Decisions with primary model result",
            today.get("gemini_primary_model_decisions_count", 0),
            all_time.get("gemini_primary_model_decisions_count", 0),
        ],
        [
            "Decisions using fallback",
            today.get("gemini_fallback_used_decisions_count", 0),
            all_time.get("gemini_fallback_used_decisions_count", 0),
        ],
        [
            "Fallback decision rate",
            _pct(today.get("gemini_fallback_decision_rate_pct")),
            _pct(all_time.get("gemini_fallback_decision_rate_pct")),
        ],
    ]
    model_usage_rows.extend([
        [f"Model assessments — {name}", today_models.get(name, 0), all_time_models.get(name, 0)]
        for name in model_names
    ])
    lines.extend([
        "",
        "### Gemini model usage (bounded audit sample)",
        "",
    ])
    lines.append(_table(["Metric", "Today (JST)", "All time sample"], model_usage_rows))
    if not all_time.get("gemini_model_usage_counts_complete", True):
        lines.append(
            f"Model usage covers only {all_time.get('gemini_model_usage_sampled_decisions', 0)} "
            f"of {all_time.get('total_decisions', 0)} all-time decisions (bounded sample)."
        )

    lines.extend([
        "",
        "## Latest persisted decision audit",
        "",
        _table(
            ["Metric", "Value"],
            [
                ["Decision time", _timestamp(latest_audit.get("generated_at_ms"), timezone_name)],
                ["Decision state", latest_audit.get("state")],
                ["Pair", latest_gemini.get("pair")],
                ["Model used", latest_gemini.get("model_used")],
                ["Fallback used", latest_gemini.get("fallback_used")],
            ],
        ),
    ])

    lines.extend(["", "### Gemini first-stage market view", ""])
    gemini_rows = []
    for item in (auto_entry.get("gemini_assessments") or [])[:3]:
        gemini_rows.append([
            item.get("pair"),
            item.get("model_used"),
            item.get("fallback_used"),
            item.get("primary_error_type"),
            item.get("primary_http_status_code"),
            item.get("market_bias"),
            item.get("trend_state"),
            item.get("momentum_state"),
            item.get("volatility_risk"),
            item.get("liquidity_risk"),
            item.get("news_risk"),
            item.get("abstain"),
            item.get("thesis"),
        ])
    lines.append(_table(
        ["Pair", "Model", "Fallback", "Primary error", "HTTP", "Bias", "Trend", "Momentum", "Volatility", "Liquidity", "News", "Abstain", "Thesis"],
        gemini_rows,
    ))

    lines.extend(["", "### Independent Python validation", ""])
    python_rows = []
    for item in (auto_entry.get("python_validations") or [])[:3]:
        python_rows.append([
            item.get("pair"),
            item.get("state"),
            item.get("news_guard_state"),
            item.get("passing_strategies"),
            item.get("rejection_reasons"),
            item.get("error_type"),
        ])
    lines.append(_table(
        ["Pair", "State", "News guard", "Passing strategies", "Rejection reasons", "Error"],
        python_rows,
    ))

    lines.extend(["", "### Current cycle rejection reasons", ""])
    current_reasons = auto_entry.get("rejection_reasons") or []
    lines.append("\n".join(f"- {_text(reason, limit=260)}" for reason in current_reasons[:12]) or "No rejection reason recorded.")
    if len(current_reasons) > 12:
        lines.append(f"- …and {len(current_reasons) - 12} more")

    strategy_outcomes = ledger.get("strategy_realized_outcomes") or []
    lines.extend(["", "## Realized P&L by entry strategy", ""])
    lines.append(_table(
        ["Strategy", "Exit fills", "Wins", "Losses", "Net realized P&L", "Profit factor"],
        [[
            item.get("strategy"),
            item.get("realized_exit_count"),
            item.get("winning_exits"),
            item.get("losing_exits"),
            _jpy(item.get("net_realized_pnl_jpy")),
            _text(item.get("profit_factor") if item.get("profit_factor") is not None else "Not defined"),
        ] for item in strategy_outcomes],
    ))
    lines.append(
        f"Unattributed legacy exits: {ledger.get('unattributed_exit_count', 0)}"
    )

    lines.extend(["", "## Open paper positions", ""])
    positions = portfolio.get("open_positions") or []
    lines.append(_table(
        ["Pair", "Quantity", "Average entry", "Cost basis", "Stop", "Target"],
        [[
            item.get("pair"),
            item.get("quantity"),
            _jpy(item.get("average_entry_price")),
            _jpy(item.get("cost_basis_jpy")),
            _jpy(item.get("stop_price_jpy")),
            _jpy(item.get("target_price_jpy")),
        ] for item in positions[:20]],
    ))

    lines.extend(["", "## Recent paper orders", ""])
    orders = portfolio.get("recent_orders") or []
    lines.append(_table(
        ["Time", "Pair", "Side", "Filled qty", "Average price", "Fee", "Status"],
        [[
            _timestamp(item.get("created_at_ms"), timezone_name),
            item.get("pair"),
            item.get("side"),
            item.get("filled_quantity"),
            _jpy(item.get("average_fill_price")),
            _jpy(item.get("fee_paid_jpy")),
            item.get("status"),
        ] for item in orders[:10]],
    ))

    lines.extend(["", "## Position management", ""])
    actions = position_management.get("actions") or []
    lines.append(_table(
        ["Pair", "State", "Reason", "Exit qty", "Remaining qty"],
        [[
            item.get("pair"),
            item.get("state"),
            item.get("reason"),
            item.get("exit_quantity"),
            item.get("remaining_quantity"),
        ] for item in actions[:10]],
    ))

    lines.extend(["", "## Market-data and backfill", ""])
    backfill = market.get("backfill_task_summary") or {}
    pair_rows = []
    for item in (market.get("pairs_prepared") or [])[:10]:
        counts = item.get("closed_history_counts") or {}
        pair_rows.append([
            item.get("pair"),
            item.get("walk_forward_history_ready"),
            counts.get("1min", 0),
            counts.get("5min", 0),
            counts.get("15min", 0),
            (item.get("historical_backfill") or {}).get("state"),
        ])
    lines.append(_table(
        ["Pair", "WF history ready", "1m bars", "5m bars", "15m bars", "Backfill"],
        pair_rows,
    ))
    lines.extend([
        "",
        "**Backfill cycle:** " + _text(backfill or "No backfill work in this run"),
        "",
        "---",
        "Realized exit statistics are grouped by the originating entry strategy when the entry order ID is available. Legacy exits without an entry reference remain unattributed. "
        "Unrealized P&L and equity are shown only when fresh market marks were available. "
        "A NO TRADE result is a valid safety outcome, not an error.",
        "",
    ])
    return "\n".join(lines)


def append_github_step_summary(markdown: str, *, path: str | None = None) -> bool:
    """Append Markdown to GitHub Actions' per-run Summary file; return False outside Actions."""
    destination = path
    if destination is None:
        import os

        destination = os.environ.get("GITHUB_STEP_SUMMARY")
    if not destination:
        return False
    with Path(destination).open("a", encoding="utf-8") as summary_file:
        summary_file.write(markdown)
        summary_file.write("\n")
    return True
