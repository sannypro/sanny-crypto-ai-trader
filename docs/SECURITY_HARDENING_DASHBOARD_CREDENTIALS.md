# Dashboard credential table — Supabase hardening

The `paper_dashboard_credentials` table stores the dashboard PBKDF2 salt and password hash. It is accessed only by the application's privileged PostgreSQL connection; it is not a public API resource.

Production migration `lock_down_paper_dashboard_credentials` was applied on 2026-12-05:
```sql
ALTER TABLE public.paper_dashboard_credentials ENABLE ROW LEVEL SECURITY;
REVOKE ALL PRIVILEGES ON TABLE public.paper_dashboard_credentials FROM anon, authenticated, PUBLIC;
```

Post-migration verification confirmed RLS enabled and SELECT privileges false for `anon`, `authenticated`, and `PUBLIC`. The application initializer now reasserts these controls whenever the table is initialized. No policy is added, so Data API roles have no access. Dashboard login continues through the server-side database connection.

The migration does not reset, alter, or delete the existing password hash or salt.


## One-time dashboard bootstrap protection

The first dashboard password setup is protected by a separate `PAPER_DASHBOARD_SETUP_TOKEN`. Set this to a random value of at least 32 characters in the deployment environment before allowing first-time setup. The dashboard sends it in the `X-Dashboard-Setup-Token` request header. The application rejects missing, incorrect, or unconfigured bootstrap tokens. Once the dashboard password exists, setup remains permanently closed and returns HTTP 409, even if the bootstrap token is later removed. This token is separate from both the dashboard password and `PAPER_DASHBOARD_TOKEN` and must never be committed to Git.

The existing production dashboard credential is preserved; this change does not reset it. Existing deployments that have already completed setup do not need the bootstrap token for normal dashboard login. Configure the token only if a fresh environment must perform its first password setup.
