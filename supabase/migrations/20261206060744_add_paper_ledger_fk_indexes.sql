-- Cover foreign-key lookups used by paper ledger reconciliation and cleanup.
-- These are additive, non-unique indexes; existing rows and accounting values are unchanged.
CREATE INDEX IF NOT EXISTS ix_paper_fills_order_id
    ON public.paper_fills (order_id);

CREATE INDEX IF NOT EXISTS ix_paper_ledger_entries_order_id
    ON public.paper_ledger_entries (order_id);

CREATE INDEX IF NOT EXISTS ix_paper_ledger_entries_fill_id
    ON public.paper_ledger_entries (fill_id);

CREATE INDEX IF NOT EXISTS ix_paper_position_lots_entry_order_id
    ON public.paper_position_lots (entry_order_id);

CREATE INDEX IF NOT EXISTS ix_paper_shadow_trades_audit_id
    ON public.paper_shadow_trade_outcomes (audit_id);
