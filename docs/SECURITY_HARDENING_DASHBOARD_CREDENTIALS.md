# Dashboard credential table — Supabase hardening

The `paper_dashboard_credentials` table stores the dashboard PBKDF2 salt and password hash. It is accessed only by the application's privileged PostgreSQL connection; it is not a public API resource.

Production migration `lock_down_paper_dashboard_credentials` was applied on 2026-12-05:
```sql
ALTER TABLE public.paper_dashboard_credentials ENABLE ROW LEVEL SECURITY;
REVOKE ALL PRIVILEGES ON TABLE public.paper_dashboard_credentials FROM anon, authenticated, PUBLIC;
```

Post-migration verification confirmed RLS enabled and SELECT privileges false for `anon`, `authenticated`, and `PUBLIC`. The application initializer now reasserts these controls whenever the table is initialized. No policy is added, so Data API roles have no access. Dashboard login continues through the server-side database connection.

The migration does not reset, alter, or delete the existing password hash or salt.
