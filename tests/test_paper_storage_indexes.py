from sanny_crypto.paper.storage import (
    paper_fills,
    paper_ledger_entries,
    paper_position_lots,
    paper_shadow_trade_outcomes,
)


def test_paper_ledger_foreign_keys_have_covering_indexes():
    expected = {
        "paper_fills": {"ix_paper_fills_order_id": ("order_id",)},
        "paper_ledger_entries": {
            "ix_paper_ledger_entries_order_id": ("order_id",),
            "ix_paper_ledger_entries_fill_id": ("fill_id",),
        },
        "paper_position_lots": {
            "ix_paper_position_lots_entry_order_id": ("entry_order_id",),
        },
        "paper_shadow_trade_outcomes": {
            "ix_paper_shadow_trades_audit_id": ("audit_id",),
        },
    }
    tables = {
        "paper_fills": paper_fills,
        "paper_ledger_entries": paper_ledger_entries,
        "paper_position_lots": paper_position_lots,
        "paper_shadow_trade_outcomes": paper_shadow_trade_outcomes,
    }

    for table_name, indexes in expected.items():
        actual = {
            index.name: tuple(column.name for column in index.columns)
            for index in tables[table_name].indexes
        }
        for index_name, columns in indexes.items():
            assert actual[index_name] == columns
